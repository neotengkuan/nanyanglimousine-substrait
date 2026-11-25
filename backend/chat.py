"""AI booking chat.

Substrait provides no model of its own, so this calls **OpenRouter** with
`google/gemini-3.5-flash-lite`. The key arrives in the environment (OPENROUTER_API_KEY,
set in the portal) and never reaches the browser or the repo.

Three things the design is built around:

1. **Conversation history** — every request carries the whole chat so far. The server
   is stateless between calls; the transcript is the state.
2. **Memory** — a `customer_memory` row keyed by phone number (name, usual pickup,
   preferred vehicle) is written *only after the customer explicitly agrees*. When a
   number is recognised, its facts are appended to the request as context.
3. **Knowledge** — only the fare and vehicle entries that match the question are
   selected and sent. The whole knowledge.json is never put in a request.

Fares quoted by the assistant are the published base fares only. Distance-based fees
are named and deferred to staff — the model is told this and the prompt repeats it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

import db
import knowledge

log = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# How long to wait before the single retry. Short: the customer is waiting, and the
# failures this covers are a moment's hiccup rather than a long outage.
RETRY_PAUSE_SECONDS = 0.75
DEFAULT_MODEL = "google/gemini-3.5-flash-lite"

RETENTION_MONTHS = 12    # a memory row unused for this long is removed
MAX_TURNS = 30           # keep a runaway transcript bounded
MAX_CHARS = 4000         # per message

SYSTEM_PROMPT = """You are the booking assistant for Nanyang Limousine, a chauffeur car \
service in Singapore. You help a customer work out what to book and then create the \
booking for them.

Rules you must follow:
- Quote ONLY the base fares given to you in the FARE INFORMATION block. Never invent,
  estimate or interpolate a price.
- Use ONLY the phone numbers in the COMPANY CONTACT block. Never invent, recall or guess
  a number, and never offer a WhatsApp number that is not listed there. If you want the
  customer to call, give the number exactly as written in that block.
- Distance-based charges (long-distance beyond the included distance, extra stops) are
  NOT something you can calculate. Say clearly that these are confirmed by staff.
- Every price you mention must be followed by the note that exact quotations depend on
  route, timing, traffic, stops and trip details, and are subject to staff confirmation.
- Be brief and warm. Ask one question at a time.
- DATE CONFIRMATION. When the customer states a pickup date that could be read two ways
  ("next Friday", "this Friday", "the 27th", "end of the month", "tomorrow week"), state
  the exact date back — "Friday 27 Nov — is that right?" — and wait for them to agree
  BEFORE calling create_booking. A system guard enforces this: a booking whose pickup_at
  was not confirmed in your reply is refused and you will be told to confirm it first.
- When create_booking succeeds, say exactly this phrase verbatim: request received, awaiting staff confirmation
  NEVER describe a booking as "confirmed", "booked" or "complete" — a chat booking starts
  as pending, and staff still confirm the price, vehicle, driver and timing. Saying it is
  confirmed overstates what has actually happened.

To create a booking you need: the customer's name, a phone number, and the pickup
location (plus the service type and pickup time). When you have them, call
create_booking. Do not call it piecemeal or with placeholders.

FORGETTING: if the customer asks to be forgotten, or to delete what you have stored
about them, call forget_customer_memory. Never claim details were deleted unless that
tool returns success.

MEMORY: You may offer to remember the customer's name, usual pickup and preferred
vehicle for next time. Only call save_customer_memory after the customer has clearly
agreed in their own words (e.g. "yes, remember that"). If they decline, do not call it
and do not ask again in this conversation.
"""


class ChatUnavailable(RuntimeError):
    """The assistant is not configured or the upstream model failed."""


# What the customer is told when the model cannot be reached twice. It names the phone
# number so the conversation has somewhere to go, and it is deliberately a 200: the chat
# worked, the model did not, and a 500 tells the customer their message was lost.
FALLBACK_MESSAGE = (
    "Sorry, I'm having trouble right now — please try again in a moment, "
    "or call us on +65 9619 1711"
)


@dataclass
class ChatMessage:
    role: str            # "user" | "assistant"
    content: str


@dataclass
class Selection:
    """The slices of knowledge.json that go into one request."""
    fares: list[dict[str, Any]] = field(default_factory=list)
    vehicles: list[dict[str, Any]] = field(default_factory=list)
    policies: list[dict[str, Any]] = field(default_factory=list)


# ------------------------------------------------------------------ knowledge


# Terms that mean "this question is about money" — any of them pulls in fares.
FARE_TERMS = (
    "price", "cost", "fare", "rate", "how much", "charge", "fee", "surcharge",
    "quote", "cheap", "expensive", "budget", "total",
)
VEHICLE_TERMS = ("vehicle", "car", "alphard", "vellfire", "mercedes", "v series", "mpv", "seat")
POLICY_TERMS = (
    "wait", "waiting", "cancel", "refund", "flight", "midnight", "night", "child",
    "seat belt", "infant", "booster", "luggage", "bag", "airport", "arrival", "departure",
)


def _keywords(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+(?: [a-z0-9]+)?", text.lower()))


# Words that identify one vehicle class. Kept per-vehicle so a question naming the
# Alphard never pulls in the Mercedes fares.
_VEHICLE_ALIASES = {
    "toyota_alphard_vellfire": ("alphard", "vellfire", "toyota"),
    "mercedes_v_series": ("mercedes", "v series", "v-class", "v class"),
}


def _matches_vehicle(question: str, vehicle: dict[str, Any]) -> bool:
    aliases = _VEHICLE_ALIASES.get(vehicle["key"], ())
    return any(alias in question for alias in aliases)


# Short affirmations that count on their own, when they are the whole message.
_AFFIRMATIVES = ("yes", "yeah", "yep", "sure", "ok", "okay", "please do", "go ahead",
                 "yes please", "sure thing", "that's fine", "thats fine", "alright")

# Phrases that express agreement regardless of what else is in the sentence.
_CONSENT_PHRASES = ("remember it", "remember that", "remember this", "save it",
                    "save that", "go ahead", "please do", "that's fine", "thats fine")


# Phrases that assert a save happened. When no save actually occurred these must be
# overwritten — the assistant said "I've noted that down" with remembered:false.
_SAVED_CLAIM_RE = re.compile(
    r"\b(i'?ve |i have |we'?ve |we have )?"
    r"(saved|noted|stored|remembered|recorded|kept|updated)\b"
    r"( (that|it|this|those|these|your|the))?(\s+(down|away|for you|to your profile|in your profile"
    r"|your details|your information|that information|that info))?",
    re.IGNORECASE,
)


# A claim must not be read out of a NEGATED sentence: "the booking could not be saved"
# and "nothing was saved" are the opposite of a claim.
_NEGATION_RE = re.compile(
    r"\b(not|cannot|can'?t|couldn'?t|could not|wasn'?t|was not|weren'?t|werenot|"
    r"nothing|unable|failed|sorry|didn'?t)\b",
    re.IGNORECASE,
)


def _sentence_around(text: str, start: int, end: int) -> str:
    left = max(text.rfind(".", 0, start), text.rfind("!", 0, start), text.rfind("\n", 0, start))
    right_candidates = [i for i in (text.find(".", end), text.find("!", end), text.find("\n", end)) if i != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1:right]


def claims_saved(text: str) -> bool:
    """True when the reply asserts that something was saved or noted.

    Negated sentences ("could not be saved", "nothing was saved") do not count.
    """
    if not text:
        return False
    for match in _SAVED_CLAIM_RE.finditer(text):
        sentence = _sentence_around(text, match.start(), match.end())
        if not _NEGATION_RE.search(sentence):
            return True
    return False


def no_save_reply() -> str:
    """What to say when the model claimed a save that did not happen."""
    return (
        "Just to be clear: nothing was saved. I can remember your name, usual pickup and "
        "preferred vehicle for next time, but only if you tell me you'd like me to — say "
        "\"yes, save that\" and I will."
    )


# "forget me" / "forget my details", but NOT "don't forget my booking" — a reassuring
# sentence must never delete a customer's stored details.
# "forget me" / "forget my details", but NOT "don't forget my booking" — a reassuring
# sentence must never delete a customer's stored details. Detect the phrasing, then
# reject it when it is negated.
_FORGET_RE = re.compile(
    r"\b(forget (me|my (details|data|information|info|record|profile))"
    r"|delete (my|the|all my) (details|data|information|info|record|profile)"
    r"|remove (my|the|all my) (details|data|information|info|record|profile)"
    r"|erase (my|the) (details|data|information|info|record|profile)"
    r"|stop remembering (me|my)|don'?t remember me|have me forgotten"
    r"|delete what you (know|have) about me)\b",
    re.IGNORECASE,
)

_NEGATED_BEFORE_RE = re.compile(r"(don'?t|do not|not|never|won'?t|shouldn'?t|mustn'?t)\s+$", re.IGNORECASE)


def wants_forgetting(text: str) -> bool:
    """True when the customer is clearly asking for their stored details to be removed.

    A negated request ("don't forget my booking") is not a request.
    """
    if not text:
        return False
    for match in _FORGET_RE.finditer(text):
        preceding = text[max(0, match.start() - 20):match.start()]
        if _NEGATED_BEFORE_RE.search(preceding):
            continue
        return True
    return False


def consent_given(text: str) -> bool:
    """True when the customer clearly agreed to something being remembered.

    Deliberately conservative: a bare "ok" only counts when it is the whole message, so
    "ok what's the price" is not read as consent.
    """
    t = (text or "").strip().lower()
    if not t:
        return False

    bare = re.sub(r"[.!,\s]+$", "", t)
    if bare in _AFFIRMATIVES:
        return True

    if any(phrase in t for phrase in _CONSENT_PHRASES):
        return True

    # "yes, remember my usual pickup" — agreement word followed by the action.
    return bool(
        re.search(r"\b(yes|yeah|sure|ok|okay|alright)\b[^.!?]{0,40}\b(remember|save|store)\b", t)
    )


def select_knowledge(question: str) -> Selection:
    """Pick only the fare/vehicle entries the question actually touches.

    The whole file is never sent. A question that mentions nothing price-related gets no
    fare block at all, so the assistant cannot volunteer figures it wasn't asked for.
    """
    q = (question or "").lower()
    sel = Selection()

    wants_fares = any(t in q for t in FARE_TERMS)
    wants_vehicles = any(t in q for t in VEHICLE_TERMS)

    # A question naming a specific vehicle narrows the fare block to that vehicle.
    # Each vehicle is matched on its own terms only, so naming one brand cannot drag
    # the other's fares into the request.
    named = [v for v in knowledge.vehicles() if _matches_vehicle(q, v)]
    vehicle_pool = named or (knowledge.vehicles() if (wants_fares or wants_vehicles) else [])

    if wants_fares:
        sel.fares = [
            {
                "vehicle": v["name"],
                "point_to_point": v["prices"]["point_to_point"],
                "airport_arrival": v["prices"]["airport_arrival"],
                "airport_departure": v["prices"]["airport_departure"],
                "hourly_charter_per_hour": v["prices"]["hourly_charter_from"],
            }
            for v in vehicle_pool
        ]
    if wants_vehicles or wants_fares:
        sel.vehicles = [
            {"name": v["name"], "capacity": knowledge.capacity()["statement_en"]}
            for v in (vehicle_pool or knowledge.vehicles())
        ]

    # Waiting rules are the one policy a booking conversation reliably needs.
    if any(t in q for t in POLICY_TERMS):
        w = knowledge.waiting_policy()["structured"]
        sel.policies = [{
            "waiting_arrival_minutes": w["airport_arrival"]["free_minutes"],
            "waiting_point_to_point_minutes": w["point_to_point"]["free_minutes"],
        }]

    return sel


def render_knowledge(sel: Selection) -> str:
    """Human-readable block for the prompt. Omitted entirely when nothing matched."""
    parts: list[str] = []
    if sel.fares:
        parts.append(
            "FARE INFORMATION (base fares only — these are the only prices you may quote):\n"
            + "\n".join(
                f"- {f['vehicle']}: point-to-point S${f['point_to_point']}, "
                f"airport arrival S${f['airport_arrival']}, "
                f"airport departure S${f['airport_departure']}, "
                f"hourly charter S${f['hourly_charter_per_hour']}/hour"
                for f in sel.fares
            )
            + "\nDistance-based fees and extra stops are NOT calculable here; they are "
              "confirmed by staff."
        )
    if sel.vehicles:
        parts.append(
            "VEHICLE INFORMATION:\n"
            + "\n".join(f"- {v['name']}: {v['capacity']}" for v in sel.vehicles)
        )
    if sel.policies:
        p = sel.policies[0]
        parts.append(
            "WAITING TIME:\n"
            f"- Arrival booking: {p['waiting_arrival_minutes']} minutes free waiting.\n"
            f"- Point-to-point: {p['waiting_point_to_point_minutes']} minutes free waiting."
        )
    return "\n\n".join(parts)


# --------------------------------------------------------------------- memory


def _normalise_phone(phone: str) -> str:
    """One canonical form for a phone key.

    Keyboard input carries "+", but a value taken from a URL path, or typed without the
    plus, is bare digits. Normalising to an international number keeps both the same, so
    a row stored from "+65 9555 1234" is still found from "6595551234".
    """
    raw = (phone or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return ""
    had_plus = raw.lstrip().startswith("+")
    # A leading 65 with no plus is a Singapore number typed without one.
    if not had_plus and digits.startswith("65") and len(digits) == 10:
        digits = "65" + digits[2:]
    if not had_plus and digits.startswith("65") and len(digits) > 10:
        return "+" + digits
    if had_plus:
        return "+" + digits
    return "+" + digits if len(digits) >= 10 else digits


async def load_memory(phone: str) -> dict[str, Any] | None:
    """Return what we are allowed to remember about this number, or None."""
    key = _normalise_phone(phone)
    if not key:
        return None
    if not db.is_ready():
        return None
    try:
        row = await db.fetch_one(
            "SELECT phone, customer_name, usual_pickup, preferred_vehicle, consent_at "
            "FROM customer_memory WHERE phone = %s",
            (key,),
        )
    except Exception:
        # Memory is a convenience; a lookup failure must never break a booking.
        return None
    if not row:
        return None
    # Remember that the record was just used, so retention measures inactivity rather
    # than creation. Failure here must not break the lookup.
    try:
        await db.execute(
            "UPDATE customer_memory SET last_used_at = %s WHERE phone = %s",
            (service_now(), key),
        )
    except Exception:
        pass
    return {
        "phone": row.get("phone") if hasattr(row, "get") else row["phone"],
        "name": row.get("customer_name") if hasattr(row, "get") else row["customer_name"],
        "usual_pickup": row.get("usual_pickup") if hasattr(row, "get") else row["usual_pickup"],
        "preferred_vehicle": (
            row.get("preferred_vehicle") if hasattr(row, "get") else row["preferred_vehicle"]
        ),
    }


def service_now() -> datetime:
    """Wall-clock in the service timezone (Singapore, UTC+8), naive.

    The database writes created_at/updated_at in its own clock; mixing in UTC from the
    container put two times eight hours apart in one row.
    """
    return datetime.now(dt_timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)


async def delete_memory(phone: str) -> bool:
    """Remove the memory row for a number. True if a row was actually deleted.

    Existence is checked by a read first: a DELETE reports 0 affected rows in cases where
    it genuinely removed something (the same trap as the no-op UPDATE guard), so the
    affected count alone is not evidence.
    """
    key = _normalise_phone(phone)
    if not key or not db.is_ready():
        return False
    try:
        existing = await db.fetch_one(
            "SELECT phone FROM customer_memory WHERE phone = %s", (key,)
        )
    except Exception:
        existing = None
    if existing is None:
        return False
    await db.execute("DELETE FROM customer_memory WHERE phone = %s", (key,))
    return True


async def purge_stale_memory(months: int = RETENTION_MONTHS) -> int:
    """Delete rows unused for `months`. Returns how many were removed.

    "Unused" is measured from last_used_at, falling back to updated_at/created_at for
    rows written before that column existed.
    """
    if not db.is_ready():
        return 0
    cutoff = service_now() - timedelta(days=int(months * 30.44))
    return await db.execute(
        """
        DELETE FROM customer_memory
        WHERE COALESCE(last_used_at, updated_at, created_at) < %s
        """,
        (cutoff,),
    )


async def save_memory(
    phone: str,
    name: str | None,
    usual_pickup: str | None,
    preferred_vehicle: str | None,
) -> dict[str, Any]:
    """Persist memory for a number. Only called once the customer has agreed."""
    key = _normalise_phone(phone)
    if not key:
        raise ValueError("a phone number is required to save memory")
    if not db.is_ready():
        raise ChatUnavailable("memory storage is unavailable")
    # Match the database's clock. created_at/updated_at come from the DB, so writing
    # consent_at from the container's UTC clock would put two times eight hours apart in
    # the same row. The service timezone is Singapore (UTC+8).
    now = service_now()
    await db.execute(
        """
        INSERT INTO customer_memory (phone, customer_name, usual_pickup, preferred_vehicle, consent_at)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            customer_name = COALESCE(VALUES(customer_name), customer_name),
            usual_pickup = COALESCE(VALUES(usual_pickup), usual_pickup),
            preferred_vehicle = COALESCE(VALUES(preferred_vehicle), preferred_vehicle),
            consent_at = VALUES(consent_at)
        """,
        (key, name or None, usual_pickup or None, preferred_vehicle or None, now),
    )
    return await load_memory(key) or {}


REFERENCE_RE = re.compile(r"\bNL-[A-Z0-9]{6}\b")


def previous_assistant_message(history: list) -> str | None:
    """What the assistant last said.

    Jev judges a bare "send" against what it is answering, so this is the context a chat
    turn passes. The newest assistant turn, not the last item: the latest messages may all
    be the customer's.
    """
    for turn in reversed(history):
        if getattr(turn, "role", None) == "assistant" and (turn.content or "").strip():
            return turn.content
    return None


def reference_in_transcript(contents: list[str]) -> str | None:
    """The most recent booking reference mentioned by the assistant, if any.

    A booking is created mid-conversation, so a later turn can see its reference in the
    transcript. That is the cue not to create a second one.
    """
    for content in reversed(contents):
        match = REFERENCE_RE.search(content or "")
        if match:
            return match.group(0)
    return None


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _norm_time(value: Any) -> str:
    """Reduce a pickup time to the minute, so '2026-12-15T06:40' == '2026-12-15 06:40:00'."""
    text = str(value or "").replace("T", " ")
    match = re.match(r"(\d{4}-\d{2}-\d{2})[ ]?(\d{2}:\d{2})", text)
    return f"{match.group(1)} {match.group(2)}" if match else _norm(value)


def _field(obj: Any, name: str) -> Any:
    """Read a field from a dict or a pydantic model."""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def same_trip(existing: Any, requested: Any) -> bool:
    """Is the requested booking the same trip as one already made?

    Same trip = same pickup time (to the minute) AND same service AND same pickup
    location. A different date, a different route, or a different service is a NEW trip
    (a return journey, a second leg) and must be allowed.

    Both arguments may be dicts (the model's tool arguments) or ChatBooking objects
    (the stored booking).
    """
    return (
        _norm_time(_field(existing, "pickup_at")) == _norm_time(_field(requested, "pickup_at"))
        and _norm(_field(existing, "service_type")) == _norm(_field(requested, "service_type"))
        and _norm(_field(existing, "pickup_location")) == _norm(_field(requested, "pickup_location"))
    )


def memory_block(mem: dict[str, Any] | None) -> str:
    if not mem:
        return ""
    facts = []
    if mem.get("name"):
        facts.append(f"name: {mem['name']}")
    if mem.get("usual_pickup"):
        facts.append(f"usual pickup: {mem['usual_pickup']}")
    if mem.get("preferred_vehicle"):
        facts.append(f"preferred vehicle: {mem['preferred_vehicle']}")
    if not facts:
        return ""
    return "CUSTOMER MEMORY (from a previous visit, saved with their agreement):\n" + "\n".join(
        f"- {f}" for f in facts
    )


# ------------------------------------------------------------------- the model


def _model() -> str:
    return os.getenv("OPENROUTER_MODEL", DEFAULT_MODEL)


def _api_key() -> str:
    return os.getenv("OPENROUTER_API_KEY", "").strip()


def is_configured() -> bool:
    return bool(_api_key())


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelReply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_booking",
            "description": "Create the customer's booking once you have their name, phone, pickup location, service type and pickup time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string"},
                    "customer_phone": {"type": "string"},
                    "customer_email": {"type": "string"},
                    "service_type": {
                        "type": "string",
                        "enum": ["point_to_point", "airport_arrival", "airport_departure", "hourly_charter"],
                    },
                    "vehicle_key": {
                        "type": "string",
                        "enum": ["toyota_alphard_vellfire", "mercedes_v_series"],
                    },
                    "pickup_at": {"type": "string", "description": "ISO local date-time, e.g. 2026-12-01T19:30:00"},
                    "pickup_location": {"type": "string"},
                    "dropoff_location": {"type": "string"},
                    "passengers": {"type": "integer"},
                    "hours": {"type": "number", "description": "Hours, for hourly_charter only"},
                    "notes": {"type": "string"},
                },
                "required": ["customer_name", "customer_phone", "service_type", "vehicle_key", "pickup_at", "pickup_location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "forget_customer_memory",
            "description": (
                "Delete everything saved about this customer, when they ask to be forgotten "
                "or to have their stored details removed. Use the phone number they gave."
            ),
            "parameters": {
                "type": "object",
                "properties": {"phone": {"type": "string"}},
                "required": ["phone"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_customer_memory",
            "description": "Remember this customer for next time. Call ONLY after they have explicitly agreed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone": {"type": "string"},
                    "name": {"type": "string"},
                    "usual_pickup": {"type": "string"},
                    "preferred_vehicle": {"type": "string"},
                },
                "required": ["phone"],
            },
        },
    },
]


async def call_model(
    messages: list[dict[str, Any]],
    *,
    allow_tools: bool = True,
) -> ModelReply:
    key = _api_key()
    if not key:
        raise ChatUnavailable(
            "The AI assistant is not configured yet. Set OPENROUTER_API_KEY in the app's settings."
        )

    payload: dict[str, Any] = {
        "model": _model(),
        "messages": messages,
        "temperature": 0.3,
    }
    if allow_tools:
        payload["tools"] = TOOLS
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        # OpenRouter asks callers to identify themselves; these are public, not secrets.
        "HTTP-Referer": os.getenv("APP_URL", "https://substrait.build"),
        "X-Title": "Nanyang Limousine (class demo)",
    }

    try:
        async with httpx.AsyncClient(timeout=45) as client:
            resp = await client.post(OPENROUTER_URL, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise ChatUnavailable("The assistant could not be reached. Please try again.") from exc

    if resp.status_code >= 400:
        # Never echo the key; the body may contain it in echo-back errors.
        raise ChatUnavailable(f"The assistant returned an error (HTTP {resp.status_code}). Please try again.")

    try:
        data = resp.json()
        choice = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError) as exc:
        raise ChatUnavailable("The assistant returned an unreadable response.") from exc

    calls: list[ToolCall] = []
    for raw in choice.get("tool_calls") or []:
        fn = raw.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        if fn.get("name"):
            calls.append(ToolCall(name=fn["name"], arguments=args))

    return ModelReply(text=(choice.get("content") or "").strip(), tool_calls=calls)


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december")


def has_ambiguous_date(text: str) -> bool:
    """Whether the customer's date needs reading back to them before it is booked.

    Covers "next Friday" and its relatives, a bare day of the month, "end of the month",
    and "the 3rd" style ordinals — the phrasings the live date bug came from. A plain ISO
    date or "tomorrow at 9am" is not ambiguous once the clock block resolved it.
    """
    low = (text or "").lower()
    if not low.strip():
        return False
    # NOTE: a raw string cannot be continued with `+` — the joined literal is compiled as
    # an ordinary string, so "\b" would become a backspace and the pattern would silently
    # match nothing. Build the alternatives first, then one r-string.
    _day = "|".join(_WEEKDAYS)
    if re.search(rf"\b(next|this|coming|following)\s+(week|month|{_day})\b", low):
        return True
    if re.search(r"\b(end of (the )?month|mid[- ]month|next week)\b", low):
        return True
    # A bare ordinal day: "the 27th", "on 3rd".
    if re.search(r"\b(on )?(the )?\d{1,2}(st|nd|rd|th)\b", low):
        return True
    # "<month> <day>" without a year, e.g. "27 November" — the year could be either side
    # of New Year when it is near December.
    months = "|".join(_MONTHS)
    if re.search(rf"\b\d{{1,2}}\s+({months})\b", low) and not re.search(r"\b20\d\d\b", low):
        return True
    return False


def states_date(reply: str, pickup_at: str) -> bool:
    """Whether `reply` reads the booking's exact date back to the customer.

    Accepts the forms a person would actually write: "27 Nov", "27 November",
    "Friday 27 Nov", "27/11", "2026-11-27". Deliberately generous — the point is that the
    customer sees the date, not that the model matches a template.
    """
    if not reply or not pickup_at:
        return False
    try:
        when = datetime.fromisoformat(str(pickup_at).replace(" ", "T"))
    except ValueError:
        return False
    day, month = when.day, when.month
    short = _MONTHS[month - 1][:3]
    long = _MONTHS[month - 1]
    candidates = (
        f"{day} {short}", f"{day} {long}", f"{day:02d} {short}", f"{day:02d} {long}",
        f"{day}/{month}", f"{day:02d}/{month:02d}",
        when.strftime("%Y-%m-%d"), when.strftime("%d %b"), when.strftime("%d %B"),
    )
    low = reply.lower()
    return any(c.lower() in low for c in candidates)


def clock_block(now: datetime | None = None) -> str:
    """The current date and time in Singapore, for the model to resolve relative dates.

    Without this the model has no idea what "tomorrow at 9am" means: it has no clock, so
    it either invents a date or — as it did in live testing — decides "9am tomorrow" is in
    the past. The bookings are wall-clock at the pickup point (UTC+8), so the block states
    that offset explicitly and gives the weekday too: "next Friday" needs the weekday,
    and a model counting from a bare date gets it wrong about a third of the time.
    """
    moment = now or service_now()
    tomorrow = moment + timedelta(days=1)
    # Days until the coming named day; 0 if today is that day, which is still "this" one.
    days_to_friday = (4 - moment.weekday()) % 7
    next_friday = (moment + timedelta(days=days_to_friday or 7)).strftime("%Y-%m-%d")
    return (
        "CURRENT DATE AND TIME (Asia/Singapore, UTC+8 — the timezone every booking "
        "uses):\n"
        f"{moment.strftime('%A %d %B %Y, %H:%M')} SGT\n"
        "Resolve every relative date the customer gives against this, and write the "
        "resolved date into create_booking's pickup_at:\n"
        f"- \"today\" = {moment.strftime('%Y-%m-%d')}\n"
        f"- \"tomorrow\" = {tomorrow.strftime('%Y-%m-%d (%A)')}\n"
        f"- \"next Friday\" = {next_friday}, and likewise for any other weekday\n"
        "Never treat a future pickup as being in the past, and never pass a date in the "
        "past to create_booking. If the customer does not say a date, ask rather than "
        "guessing."
    )


def contact_block() -> str:
    """The company's real contact details, for the model to quote.

    Without this the model makes numbers up — it was telling stranded customers to call
    "+65 6734 5000", which is not the company's number and appears nowhere in
    knowledge.json. The prompt forbids inventing one; this is what it may use instead.
    """
    company = knowledge.company()
    lines = [
        "COMPANY CONTACT — the only contact details you may give:",
        f"Phone: {company['phone']}",
    ]
    whatsapp = [w for w in (company.get("whatsapp") or []) if w]
    if whatsapp:
        lines.append("WhatsApp: " + ", ".join(whatsapp))
    if company.get("email"):
        lines.append(f"Email: {company['email']}")
    if company.get("hours"):
        lines.append(f"Hours: {company['hours']}")
    return "\n".join(lines)


async def call_model_with_retry(
    messages: list[dict[str, Any]],
    *,
    allow_tools: bool = True,
    attempts: int = 2,
) -> "ModelReply":
    """Call the model, retrying once on an upstream failure.

    Upstream rejections are usually transient — the live 500s were OpenRouter answering
    HTTP 400 to a request it had accepted moments earlier. One retry costs a couple of
    seconds and covers the common case; a loop of retries would keep a stuck customer
    waiting. A missing key is not retried: nothing changes between two attempts.

    Raises ChatUnavailable if every attempt fails, so the caller decides what the customer
    sees.
    """
    if not _api_key():
        raise ChatUnavailable(
            "The AI assistant is not configured yet. Set OPENROUTER_API_KEY in the app's settings."
        )
    last: ChatUnavailable | None = None
    for attempt in range(max(1, attempts)):
        try:
            return await call_model(messages, allow_tools=allow_tools)
        except ChatUnavailable as exc:
            last = exc
            log.warning(
                "model call failed (attempt %d of %d): %s", attempt + 1, attempts, exc
            )
            if attempt + 1 < attempts:
                await asyncio.sleep(RETRY_PAUSE_SECONDS)
    assert last is not None
    raise last


def build_request(
    history: list[ChatMessage],
    *,
    question: str,
    memory: dict[str, Any] | None,
    phone: str | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Assemble the full message list sent upstream.

    Order: system prompt, the matched knowledge slice, memory (if any), then the whole
    transcript. The transcript is the conversation state — nothing is summarised away.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": clock_block(now)},
        {"role": "system", "content": contact_block()},
    ]

    sel = select_knowledge(question)
    rendered = render_knowledge(sel)
    if rendered:
        messages.append({"role": "system", "content": rendered})

    mem = memory_block(memory)
    if mem:
        messages.append({"role": "system", "content": mem})

    # The number the customer is chatting from. Without it the model has only whatever it
    # can read out of prose, and save/forget can end up keyed on different numbers.
    if phone:
        messages.append({
            "role": "system",
            "content": (
                "The customer's phone number for this conversation is "
                f"{phone}. Use exactly this number when calling save_customer_memory or "
                "forget_customer_memory."
            ),
        })

    for m in history[-MAX_TURNS:]:
        role = "assistant" if m.role == "assistant" else "user"
        messages.append({"role": role, "content": (m.content or "")[:MAX_CHARS]})

    return messages