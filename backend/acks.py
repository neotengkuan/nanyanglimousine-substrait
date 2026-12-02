"""Acknowledgement links: minting, resolving, and recording what a driver or passenger did.

Two links per booking, one row per role in `booking_acknowledgements`. The token is the
whole credential (see V6), so this module is careful about three things:

  * **Tokens are minted lazily, on read.** `POST /api/bookings` is deliberately untouched:
    the request says booking creation must not change, and a Jev-sized failure must never
    sit inside a customer's booking. A booking that predates this feature gets its links
    the first time anyone asks for them.
  * **The page shows one booking, and no contact details.** `BY_TOKEN` joins only the
    columns the page needs; customer name, email and phone never leave the server.
  * **Times are one-way.** `acknowledged_at` and `arrived_at` are set with
    `WHERE ... IS NULL`, so a replay or a double tap keeps the first timestamp rather than
    moving it.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

import chat
import db

ROLES = ("driver", "passenger")

# A link stops working this long after pickup. Long enough that a driver can acknowledge
# on the way, short enough that an old link is not a standing key to a booking.
VALID_FOR = timedelta(hours=2)

# The arrival confirmation opens this long before pickup. Without a gate a driver could
# claim arrival a day early from a link they already hold, and the 15-minute check would
# never fire — the rule would be defeated by the cheapest possible action.
ARRIVE_OPENS = timedelta(minutes=30)

# What the public page may know about the booking. NOT customer_name/email/phone, and not
# admin_notes; anyone with the link is a stranger.
_BOOKING_FIELDS = """
    b.id AS booking_id, b.reference, b.service_type, b.vehicle_key,
    b.pickup_at, b.pickup_location, b.dropoff_location, b.passengers,
    b.flight_number, b.status, b.driver_name
"""


def _iso(value: Any) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%S") if isinstance(value, datetime) else value


def now() -> datetime:
    """Naive wall-clock in the service timezone, matching every other time in the app."""
    return chat.service_now()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def is_expired(pickup_at: datetime, at: datetime | None = None) -> bool:
    return (at or now()) > pickup_at + VALID_FOR


def arrival_open(pickup_at: datetime, at: datetime | None = None) -> bool:
    """Whether the driver may claim arrival yet: from T-30 min until the link expires."""
    moment = at or now()
    return pickup_at - ARRIVE_OPENS <= moment <= pickup_at + VALID_FOR


async def ensure_tokens(booking_id: int) -> dict[str, str]:
    """The two tokens for a booking, creating any that are missing. Idempotent.

    `ON DUPLICATE KEY UPDATE id = id` makes the insert a no-op when a row already exists,
    so two concurrent readers mint one pair between them and neither overwrites the other's
    token.
    """
    tokens: dict[str, str] = {}
    for role in ROLES:
        await db.execute(
            """
            INSERT INTO booking_acknowledgements (booking_id, role, token)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE id = id
            """,
            (booking_id, role, new_token()),
        )
    rows = await db.fetch_all(
        "SELECT role, token FROM booking_acknowledgements WHERE booking_id = %s",
        (booking_id,),
    )
    tokens = {str(r["role"]): str(r["token"]) for r in rows}
    return {role: tokens[role] for role in ROLES if role in tokens}


VOID_REASSIGNED = "reassigned"


async def reassign_driver(booking_id: int, previous_driver: str | None) -> str:
    """Replace the driver's token, and keep the old one so its holder gets a real answer.

    Called when the driver on a booking changes. The old token is moved to
    `voided_ack_tokens` before the live one is replaced: after this the link in the old
    driver's WhatsApp says the trip was reassigned, instead of "not a valid link" — which
    would leave them phoning the office to ask why their link broke.

    The new token has no acknowledgement and no arrival time: those are facts about the
    previous driver, and carrying them over would tell the office the new driver had
    confirmed a trip they have never seen.
    """
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT token FROM booking_acknowledgements WHERE booking_id = %s AND role = 'driver'",
            (booking_id,),
        )
        row = await cur.fetchone()
        if row is not None:
            old = str(row["token"] if isinstance(row, dict) else row[0])
            await cur.execute(
                """
                INSERT INTO voided_ack_tokens (token, booking_id, role, driver_name, reason)
                VALUES (%s, %s, 'driver', %s, %s)
                ON DUPLICATE KEY UPDATE voided_at = voided_at
                """,
                (old, booking_id, previous_driver, VOID_REASSIGNED),
            )
        await cur.execute(
            """
            UPDATE booking_acknowledgements
            SET token = %s, acknowledged_at = NULL, arrived_at = NULL, feedback = NULL,
                feedback_light = NULL
            WHERE booking_id = %s AND role = 'driver'
            """,
            (new_token(), booking_id),
        )
    return "reassigned"


async def voided_reason(token: str) -> str | None:
    """Why a token was voided, if it was — 'reassigned' today.

    Deliberately separate from `resolve`: a voided token must never open a booking, but
    the page still needs to say something more useful than "invalid".
    """
    if not token:
        return None
    row = await db.fetch_one(
        "SELECT reason FROM voided_ack_tokens WHERE token = %s", (token,)
    )
    return str(row["reason"]) if row else None


async def resolve(token: str) -> dict | None:
    """The booking behind a token, or None if the token is unknown or voided."""
    if not token or len(token) < 20:
        # A short or empty value cannot be a minted token; skip the query rather than let
        # a probe shape the response.
        return None
    row = await db.fetch_one(
        f"""
        SELECT {_BOOKING_FIELDS},
               a.role, a.acknowledged_at, a.arrived_at, a.feedback_light,
               a.rating, a.rated_at, a.response, a.responded_at, b.external_ref
        FROM booking_acknowledgements a
        JOIN bookings b ON b.id = a.booking_id
        WHERE a.token = %s
        """,
        (token,),
    )
    if row is None:
        return None
    out = dict(row)
    for key in ("acknowledged_at", "arrived_at", "pickup_at", "rated_at", "responded_at"):
        if out.get(key) is not None:
            out[key] = _iso(out[key])
    return out


async def get(booking_id: int, role: str) -> dict | None:
    row = await db.fetch_one(
        "SELECT * FROM booking_acknowledgements WHERE booking_id = %s AND role = %s",
        (booking_id, role),
    )
    return row


async def acknowledge(booking_id: int, role: str, feedback: str | None = None) -> datetime | None:
    """Record the acknowledgement once. Returns the timestamp that is now on record."""
    at = now()
    await db.execute(
        """
        UPDATE booking_acknowledgements
        SET acknowledged_at = %s, feedback = COALESCE(%s, feedback)
        WHERE booking_id = %s AND role = %s AND acknowledged_at IS NULL
        """,
        (at, (feedback or "").strip() or None, booking_id, role),
    )
    row = await get(booking_id, role)
    return row["acknowledged_at"] if row else None


async def arrive(booking_id: int, role: str = "driver") -> datetime | None:
    """Record arrival at the pickup point once, for the driver or (since 2 Dec 2026) the
    passenger: each presses "I've arrived" only when they are actually there."""
    if role not in ROLES:
        return None
    at = now()
    await db.execute(
        """
        UPDATE booking_acknowledgements
        SET arrived_at = %s
        WHERE booking_id = %s AND role = %s AND arrived_at IS NULL
        """,
        (at, booking_id, role),
    )
    row = await get(booking_id, role)
    return row["arrived_at"] if row else None


# ------------------------------------------------------------------ after-trip feedback
#
# A star rating (1 to 5) and a message, from the passenger and from the driver. It opens at
# pickup and stays open FEEDBACK_FOR after it, which is why a link now lives longer than the
# 2-hour acknowledgement window: acknowledging and arriving still close at pickup + 2 h, and
# only feedback stays open after that.
FEEDBACK_FOR = timedelta(days=7)


def link_alive(pickup_at: datetime, at: datetime | None = None) -> bool:
    """Whether the link opens at all (for feedback, up to 7 days after pickup)."""
    return (at or now()) <= pickup_at + FEEDBACK_FOR


def feedback_open(pickup_at: datetime, at: datetime | None = None) -> bool:
    moment = at or now()
    return pickup_at <= moment <= pickup_at + FEEDBACK_FOR


async def rate(booking_id: int, role: str, rating: int, comment: str | None) -> datetime | None:
    """Record the rating once (a second submission keeps the first). Returns rated_at."""
    if role not in ROLES or not 1 <= int(rating) <= 5:
        return None
    await db.execute(
        """
        UPDATE booking_acknowledgements
        SET rating = %s, rating_comment = %s, rated_at = %s
        WHERE booking_id = %s AND role = %s AND rated_at IS NULL
        """,
        (int(rating), (comment or "").strip()[:1000] or None, now(), booking_id, role),
    )
    row = await get(booking_id, role)
    return row["rated_at"] if row else None


# ------------------------------------------------------------------ update my details
#
# Each person may change their own contact details only, never the trip: a new time or
# address changes the fare, so those still go through staff. Field -> bookings column.
DETAIL_FIELDS = {
    "passenger": {
        "name": ("customer_name", 120), "phone": ("customer_phone", 40),
        "email": ("customer_email", 254), "wechat_id": ("wechat_id", 80),
        "flight_number": ("flight_number", 20), "pickup_note": ("notes", 1000),
    },
    "driver": {
        "name": ("driver_name", 120), "phone": ("driver_phone", 40),
        "email": ("driver_email", 254), "car_plate": ("driver_plate", 20),
    },
}
# Fields that must never be emptied: the booking needs a way to reach the passenger.
REQUIRED_DETAILS = {"passenger": ("name", "phone", "email"), "driver": ()}


def validate_details(role: str, values: dict) -> tuple[dict, str | None]:
    """The accepted changes as {column: value}, or an error message. Pure."""
    import re

    allowed = DETAIL_FIELDS.get(role)
    if allowed is None:
        return {}, "Unknown role."
    out: dict = {}
    for field, raw in values.items():
        if field not in allowed or raw is None:
            continue
        column, limit = allowed[field]
        value = str(raw).strip()
        if len(value) > limit:
            return {}, f"{field.replace('_', ' ').capitalize()} is too long."
        if not value and field in REQUIRED_DETAILS[role]:
            return {}, f"{field.replace('_', ' ').capitalize()} cannot be empty."
        if field == "email" and value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            return {}, "That email address does not look right."
        if field == "phone" and value and len(re.sub(r"\D", "", value)) < 8:
            return {}, "Please give the phone number with its country code, e.g. +65 9123 4567."
        if field in ("car_plate", "flight_number"):
            value = value.upper()
        out[column] = value or None
    return out, None


async def get_details(booking_id: int, role: str) -> dict:
    allowed = DETAIL_FIELDS[role]
    columns = ", ".join(column for column, _ in allowed.values())
    row = await db.fetch_one(f"SELECT {columns} FROM bookings WHERE id = %s", (booking_id,))
    row = row or {}
    return {field: row.get(column) for field, (column, _) in allowed.items()}


async def update_details(booking_id: int, role: str, changes: dict) -> None:
    """`changes` comes from validate_details, so its keys are known column names."""
    if not changes:
        return
    assignments = ", ".join(f"{column} = %s" for column in changes)
    await db.execute(
        f"UPDATE bookings SET {assignments} WHERE id = %s",
        (*changes.values(), booking_id),
    )


async def set_feedback_light(booking_id: int, role: str, light: str) -> None:
    await db.execute(
        "UPDATE booking_acknowledgements SET feedback_light = %s WHERE booking_id = %s AND role = %s",
        (light, booking_id, role),
    )


# ------------------------------------------------------------------ the other answers
#
# Besides acknowledging and arriving, each person has one way to say "something is wrong",
# exactly as in the Power Automate response flows (2 Dec 2026). Each opens a RED case so the
# office acts at once. Answer: (which role may give it, in which window).
RESPONSES = {
    "cancel": ("passenger", "ack"),      # T-60: please do not proceed
    "unable": ("driver", "ack"),         # T-60: I cannot do this job
    "help": ("passenger", "arrival"),    # T-15: I cannot find my driver
    "issue": ("driver", "arrival"),      # T-15: I have a problem at the pickup
}

RESPONSE_TEXT = {
    "cancel": "passenger asks not to proceed with the trip",
    "unable": "driver is unable to do the job — reassign",
    "help": "passenger cannot find the driver",
    "issue": "driver reports a problem at the pickup",
}


def response_allowed(action: str, role: str, pickup_at: datetime, at: datetime | None = None) -> str | None:
    """None when this person may give this answer now, else why not. Pure."""
    if action not in RESPONSES:
        return "Unknown answer."
    want_role, window = RESPONSES[action]
    if role != want_role:
        return "This answer is not available on this link."
    moment = at or now()
    if is_expired(pickup_at, moment):
        return "This link has closed for answers."
    if window == "ack" and moment >= pickup_at:
        return "The pickup time has passed; please WhatsApp us."
    if window == "arrival" and not arrival_open(pickup_at, moment):
        opens = pickup_at - ARRIVE_OPENS
        return f"This opens at {opens.strftime('%H:%M')}, 30 minutes before pickup."
    return None


async def respond(booking_id: int, role: str, action: str, note: str | None) -> datetime | None:
    """Record the person's latest answer (a later answer replaces an earlier one)."""
    if action not in RESPONSES or role not in ROLES:
        return None
    at = now()
    await db.execute(
        """
        UPDATE booking_acknowledgements
        SET response = %s, response_note = %s, responded_at = %s
        WHERE booking_id = %s AND role = %s
        """,
        (action, (note or "").strip()[:1000] or None, at, booking_id, role),
    )
    return at
