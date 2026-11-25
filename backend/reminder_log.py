"""Reminder bookkeeping: has this booking had this reminder, and how did it go?

A reminder now happens *before* its case exists (the acknowledgement request at T-60, the
case at T-45; arrival at T-15, case at pickup), so the send cannot be recorded on a case.
This table is the record that always exists, and it is also the once-only lock.

The claim is an INSERT driven by the primary key rather than a read-then-write: MySQL
reports whether the row was created, and only the caller that created it may send. Two
runs landing on the same minute therefore send once between them.
"""
from __future__ import annotations

import logging
from datetime import datetime

import chat
import db

log = logging.getLogger(__name__)

STATE_SENT = "sent"
STATE_FAILED = "failed"
STATE_SKIPPED = "skipped"


async def claim(booking_id: int, kind: str, at: datetime) -> bool:
    """Take the right to send this reminder. True for exactly one caller.

    The row is inserted with its `sent_at` already set, so a crash between claiming and
    sending leaves a reminder that reads as sent and is not retried — the same trade-off
    the V9 stamp made, and for the same reason: a retry loop against a broken mailer is
    worse than one missed nudge that the case will still surface.
    """
    affected = await db.execute(
        """
        INSERT INTO booking_reminders (booking_id, kind, sent_at)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE booking_id = booking_id
        """,
        (booking_id, kind, at),
    )
    # MySQL: 1 for a real insert, 0 for the no-op duplicate. 2 would be an update, which
    # the `ON DUPLICATE KEY UPDATE booking_id = booking_id` cannot produce.
    return affected == 1


async def record(booking_id: int, kind: str, state: str, error: str | None) -> None:
    """Note how the claimed reminder went. Best effort: never breaks the run."""
    if state not in (STATE_SENT, STATE_FAILED, STATE_SKIPPED):
        state = STATE_FAILED
    try:
        await db.execute(
            "UPDATE booking_reminders SET state = %s, error = %s "
            "WHERE booking_id = %s AND kind = %s",
            (state, (error or "")[:300] or None, booking_id, kind),
        )
    except Exception:          # noqa: BLE001
        log.warning("could not record reminder outcome for booking %s", booking_id,
                    exc_info=True)


async def get(booking_id: int, kind: str) -> dict | None:
    row = await db.fetch_one(
        "SELECT sent_at, state, error FROM booking_reminders "
        "WHERE booking_id = %s AND kind = %s",
        (booking_id, kind),
    )
    if row is None:
        return None
    out = dict(row)
    if isinstance(out.get("sent_at"), datetime):
        out["sent_at"] = out["sent_at"].strftime("%Y-%m-%dT%H:%M:%S")
    return out


async def latest_error(booking_id: int) -> tuple[str, str | None] | None:
    """(state, error) of the most recent failed reminder for a booking, if any.

    Used when a case opens after the fact, so a mail failure recorded at T-60 still shows
    up on the case that is raised at T-45.
    """
    row = await db.fetch_one(
        "SELECT state, error FROM booking_reminders "
        "WHERE booking_id = %s AND state = %s ORDER BY sent_at DESC LIMIT 1",
        (booking_id, STATE_FAILED),
    )
    return (str(row["state"]), row.get("error")) if row else None


# ---------------------------------------------------------------- reminder kinds
#
# Kept here so `reminders` and `checks` agree on the strings that appear in the table.
KIND_ACK = "ack"
KIND_ARRIVAL = "arrival"