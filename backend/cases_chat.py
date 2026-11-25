"""Turning a chat turn into a case — only when it earned one.

The chat's job is to answer the customer. Triaging the message must never delay that
answer, change it, or fail the request, so the work runs in a FastAPI background task
after the response has been built.

What gets stored is deliberately narrow:

  * triage MUST have succeeded — an unavailable triage stores nothing on chat (DL6). A
    message we could not judge is not evidence that a person is needed, and saving every
    message while the key is unset would fill the queue with noise;
  * the light must be AMBER or RED — GREEN is the chatbot's business and is never stored;
  * a replay must not add a second row, so the case carries an `open_key` built from the
    conversation and the message.
"""
from __future__ import annotations

import hashlib
import logging
import re

from starlette.concurrency import run_in_threadpool

import cases
import chat
import db
import notify
import triage

log = logging.getLogger(__name__)

# Reported on the case so staff can tell a chat case from a hand-logged one even when the
# conversation id is missing.
ORIGIN = "chat"


def open_key(conversation_id: str | None, message: str) -> str | None:
    """The dedupe key for one message in one conversation.

    None when there is no conversation id: without it, two different customers sending the
    same words must not collapse into one case, and there is nothing safe to key on.
    """
    if not conversation_id:
        return None
    digest = hashlib.sha256(message.strip().encode("utf-8")).hexdigest()[:16]
    return f"chat:{conversation_id}:{digest}"


# Intent where a person genuinely needs to see the message, whatever the confidence was.
# A booking enquiry or a fare question is not one of these: AMBER for those means "the
# model was unsure how urgent it is", and routing every hesitant fare question to staff
# would bury the queue in work the chatbot already handles.
STAFF_INTENTS = ("complaint", "driver_status", "lost_item")


def needs_person(result: triage.Triage) -> bool:
    """Whether this message genuinely needs a person, not merely an unsure model.

    RED always does — that is what RED means. AMBER does only when the intent itself is
    one a person should handle. Live testing found the failure this prevents: a plain
    booking enquiry ("I need a car from Changi T3 to Marina Bay Sands tomorrow at 9am"),
    rated AMBER only because Jev was unsure of the urgency, raised a case and had the
    reply ask for a booking reference the customer had no reason to have.

    An unavailable triage never does: nothing was judged, so nothing is queued (chat
    stores nothing in that case — an earlier, deliberate rule).
    """
    if not result.available:
        return False
    if result.light == "RED":
        return True
    if result.light == "AMBER":
        return str(result.intent or "") in STAFF_INTENTS
    return False


def should_store(result: triage.Triage) -> bool:
    """The one place that decides whether a chat message becomes a case."""
    return needs_person(result)


async def store(
    message: str,
    result: triage.Triage,
    *,
    conversation_id: str | None = None,
    contact: str | None = None,
    booking_reference: str | None = None,
) -> int | None:
    """Save an already-decided AMBER/RED case. Returns its id, or None for a replay.

    Split out of `record` so the chat route can decide the light first (it needs it to
    word the reply) and then store without asking Jev a second time.
    """
    try:
        case_id = await cases.create_case(
            origin=ORIGIN,
            contact=contact,
            message=message,
            booking_reference=booking_reference,
            conversation_id=conversation_id,
            intent=result.intent,
            urgency=result.urgency,
            mood=result.mood,
            send_now=result.send_now,
            light=result.light,
            reason=result.reason,
            open_key=open_key(conversation_id, message),
        )
        return case_id
    except Exception:          # noqa: BLE001 — a case is best effort, never fatal
        log.warning("storing a chat case failed", exc_info=True)
        return None


async def record(
    message: str,
    *,
    conversation_id: str | None = None,
    phone: str | None = None,
    booking_reference: str | None = None,
    booking_draft_complete: bool = False,
) -> int | None:
    """Triage one message and store it if it warrants a case. The one-shot form.

    The chat route does this in two steps so it can word the reply between them
    (`triage.ask` alongside the model, then `store`); this wrapper is for anything that
    just wants the whole job done, and keeps one copy of the decision.
    """
    try:
        result = await run_in_threadpool(
            triage.triage, message,
            booking_draft_complete=booking_draft_complete,
        )
        if not should_store(result):
            return None
        case_id = await store(
            message,
            result,
            conversation_id=conversation_id,
            contact=(phone or "").strip() or None,
            booking_reference=booking_reference,
        )
        if case_id is not None:
            await notify.notify_red(await cases.get_case(case_id))
        return case_id
    except Exception:          # noqa: BLE001 — a background task must not raise
        log.warning("chat triage failed for a message; nothing stored", exc_info=True)
        return None


# ------------------------------------------------------- finding contact details
#
# The reply asks the customer for a booking reference or a mobile number when a case
# reaches staff with neither. The *next* message usually carries it, and this is what
# finds it. Both patterns are deliberately conservative: a false positive here puts
# someone else's booking on a case.

_SG_MOBILE = re.compile(r"(?<![\d])(?:\+?65[\s-]?)?([689]\d{3}[\s-]?\d{4})(?![\d])")
_ANY_PHONE = re.compile(r"(?<![\d])(\+\d{8,15})(?![\d])")


def phone_in(text: str) -> str | None:
    """A mobile number the customer typed, normalised the way `chat.load_memory` keys it.

    Singapore mobiles start 6, 8 or 9, written with or without +65 and with optional
    spaces or dashes. A bare 8-digit number is accepted only when it is not part of
    something longer, so an order number is not mistaken for a phone.
    """
    if not text:
        return None
    match = _SG_MOBILE.search(text)
    if match:
        found = re.sub(r"\D", "", match.group(1))
        if len(found) == 8:
            # A bare local mobile is a Singapore number; say so, so the key is the
            # "+6591234567" form the rest of the app stores. chat._normalise_phone leaves
            # an 8-digit input alone (it is thinking of memory keys), so do it here.
            return "+65" + found
        return chat._normalise_phone("+" + found)
    match = _ANY_PHONE.search(text)
    if match:
        return chat._normalise_phone(match.group(1))
    return None


def digits(phone: str | None) -> str:
    return re.sub(r"\D", "", phone or "")


def same_phone(a: str | None, b: str | None) -> bool:
    """Whether two numbers are the same, tolerating how they were typed.

    A Singapore mobile written "9123 4567", "+65 9123 4567" or "6591234567" is one number.
    Compared on the last eight digits, which is what distinguishes a mobile; that also
    matches the same mobile under a different country-code spelling.
    """
    left, right = digits(a), digits(b)
    if len(left) < 8 or len(right) < 8:
        return False
    return left[-8:] == right[-8:]


def reference_in(text: str) -> str | None:
    """A booking reference in the message, by the same rule the assistant uses."""
    match = chat.REFERENCE_RE.search(text or "")
    return match.group(0) if match else None


def contact_for(phone: str | None, text: str) -> str | None:
    """The contact to store on a case: a number the customer typed, else the number the
    page already had (they gave it when booking), else nothing."""
    return phone_in(text) or (phone or "").strip() or None


async def follow_up(text: str, *, conversation_id: str | None) -> int | None:
    """Attach this message's details to the conversation's open case, if any.

    Returns the updated case's id, or None when there was nothing to update (no open case,
    or the message carried neither a reference nor a number). A booking named here is
    linked on the case, and the booking is only accepted if it exists — a typo must not
    put an invented reference in front of staff.
    """
    try:
        existing = await cases.open_case_for_conversation(conversation_id or "")
        if existing is None:
            return None
        reference = reference_in(text)
        contact = phone_in(text)
        if reference and not await _known_booking(reference):
            log.info("chat follow-up named %s, which is not a booking", reference)
            reference = None
        if not reference and contact:
            # A number can identify the booking too, by the same rule the chat uses to
            # recognise a returning customer: the number the booking was made with.
            reference = await _booking_for_phone(contact)
        if not reference and not contact:
            return None
        updated = await cases.set_contact(existing["id"], contact, reference)
        return updated["id"] if updated else None
    except Exception:          # noqa: BLE001 — a background task must not raise
        log.warning("chat follow-up failed", exc_info=True)
        return None


async def _booking_for_phone(phone: str) -> str | None:
    """The most recent live booking made with this number, if any.

    Read as a short list and matched in Python with `same_phone`, because phone numbers are
    stored as typed ("+65 9123 4001") and a SQL equality would miss most spellings.
    """
    try:
        rows = await db.fetch_all(
            """
            SELECT reference, customer_phone FROM bookings
            WHERE customer_phone IS NOT NULL AND customer_phone <> ''
            ORDER BY created_at DESC, id DESC
            LIMIT 50
            """
        )
    except Exception:          # noqa: BLE001 — no link is better than a wrong one
        return None
    for row in rows:
        if same_phone(row.get("customer_phone"), phone):
            return str(row["reference"])
    return None


async def _known_booking(reference: str) -> bool:
    try:
        row = await db.fetch_one(
            "SELECT reference FROM bookings WHERE reference = %s", (reference,)
        )
        return row is not None
    except Exception:          # noqa: BLE001 — unknown is the safe answer
        return False


# --------------------------------------------------------------- the reply text
#
# The reply is built here, as a pure function, so its wording is testable and there is one
# place that decides when to ask for contact details.
#
# This is the one case where triage *does* shape the reply. Until 2026-11-25 the rule was
# that triage ran behind the reply and changed nothing; the request then made the reply
# depend on whether a case with no contact details was raised. The compromise is
# `parallel_triage` in main: the Jev call is started alongside the chat model so the
# added wait is the difference between them, not the sum.

# The company number comes from knowledge.json, the app's only authority for it; callers
# pass it in. Shown here for readability.
# A stable fragment of the ask, so the API response can report whether the customer was
# asked without the caller guessing from the wording.
ASK_FOR_CONTACT_MARK = "flagged this for our team"

ASK_FOR_CONTACT = (
    "Sorry for the trouble — I've flagged this for our team. So they can find your "
    "booking, please reply with your booking reference (it looks like NL-ABC123) or the "
    "mobile number you booked with. You can also call us on {phone}."
)


def needs_contact(result: triage.Triage, *, booking_reference: str | None,
                  phone: str | None) -> bool:
    """Whether the reply should ask for a reference or a number.

    Only for a case that actually reached staff — the same `needs_person` rule, so the ask
    can never appear without a case behind it — and that has neither a booking to point at
    nor a number to call. Asking on a GREEN reply would be noise, and asking when we
    already have a number is pointless.
    """
    return (
        needs_person(result)
        and not (booking_reference or "").strip()
        and not (phone or "").strip()
    )


def reply_with_contact_request(text: str, phone: str) -> str:
    """Append the request to the assistant's own reply, keeping what it said.

    Appended rather than replacing: the assistant has usually answered the question that
    was asked, and throwing that away to ask for a number would be worse for the customer.
    """
    ask = ASK_FOR_CONTACT.format(phone=phone)
    base = (text or "").strip()
    return f"{base}\n\n{ask}" if base else ask
