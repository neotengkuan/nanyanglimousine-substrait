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
    b.flight_number, b.status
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


async def resolve(token: str) -> dict | None:
    """The booking behind a token, or None if the token is unknown."""
    if not token or len(token) < 20:
        # A short or empty value cannot be a minted token; skip the query rather than let
        # a probe shape the response.
        return None
    row = await db.fetch_one(
        f"""
        SELECT {_BOOKING_FIELDS},
               a.role, a.acknowledged_at, a.arrived_at, a.feedback_light
        FROM booking_acknowledgements a
        JOIN bookings b ON b.id = a.booking_id
        WHERE a.token = %s
        """,
        (token,),
    )
    if row is None:
        return None
    out = dict(row)
    for key in ("acknowledged_at", "arrived_at", "pickup_at"):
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


async def arrive(booking_id: int) -> datetime | None:
    """Record the driver's arrival once. Returns the timestamp on record."""
    at = now()
    await db.execute(
        """
        UPDATE booking_acknowledgements
        SET arrived_at = %s
        WHERE booking_id = %s AND role = 'driver' AND arrived_at IS NULL
        """,
        (at, booking_id),
    )
    row = await get(booking_id, "driver")
    return row["arrived_at"] if row else None


async def set_feedback_light(booking_id: int, role: str, light: str) -> None:
    await db.execute(
        "UPDATE booking_acknowledgements SET feedback_light = %s WHERE booking_id = %s AND role = %s",
        (light, booking_id, role),
    )