"""The staff case queue — everything that needs a person, in one table.

A *case* is one thing a human has to look at: a chat message triaged AMBER or RED,
feedback left on an acknowledgement link, a booking the acknowledgement check found at
risk, or a contact a staff member logged by hand. The queue is ordered by light
(RED, AMBER, GREEN), newest first within a light.

This module is the only place that touches the `cases` table. It holds the allowed
values and the ordering, and nothing else: what a light *means* lives in
`scripts/limo_jev.py` (imported through `triage`), and what creates a case lives in the
routes and in `checks`.

Two design points worth knowing before editing:

  * `open_key` is the duplicate guard, enforced by a unique index. A case that can be
    raised more than once (the same chat message replayed, the same booking checked every
    5 minutes) carries a key; the insert is `ON DUPLICATE KEY UPDATE id = id`, so a
    repeat writes nothing and `create_case` returns None. The key is **never cleared** —
    resolving a case must not let the same window raise it again. Rows that need no
    dedupe carry NULL, and MySQL allows any number of NULLs in a unique index.

  * Times are naive wall-clock in the service timezone, through `chat.service_now()`,
    because the database's clock and the container's clock are eight hours apart and
    mixing them put two different times in one row before (see `chat.service_now`).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import chat
import db

LIGHTS = ("RED", "AMBER", "GREEN")
ORIGINS = ("chat", "ack", "check", "whatsapp", "email", "phone")
STATUSES = ("new", "in_progress", "resolved")

# The origins a staff member may type in themselves. The others are set by the system, so
# a hand-made case can never pretend to be a triaged chat message or a check result.
MANUAL_ORIGINS = ("whatsapp", "email", "phone")

# The default view: work still to do. Resolved cases are kept (and shown under their own
# tab) until retention removes them, but they must not bury the live queue.
OPEN_STATUSES = ("new", "in_progress")

# Resolved cases are removed by this after they have been resolved (not after creation:
# a case that sat open for a week should still get its full 90 days of history).
RETENTION_DAYS = 90

# RED first, then AMBER, then GREEN; newest first within a light; id breaks ties so the
# order is total and stable across two cases created in the same second.
_ORDER = """
ORDER BY CASE light WHEN 'RED' THEN 0 WHEN 'AMBER' THEN 1 ELSE 2 END,
         created_at DESC, id DESC
"""

_COLUMNS = (
    "id, origin, contact, message, booking_reference, conversation_id, intent, "
    "urgency, mood, send_now, light, reason, status, resolved_at, created_at, updated_at, "
    "booking_status, notify_state, notify_error, reminder_state, reminder_error, "
    "draft_reply, draft_state, draft_note"
)


def _iso(value: Any) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S") if isinstance(value, datetime) else value


def _row(row: dict) -> dict:
    """One case as the API returns it: JSON-safe, with numbers as floats."""
    out = dict(row)
    for key in ("urgency", "mood", "send_now"):
        if out.get(key) is not None:
            out[key] = float(out[key])
    for key in ("resolved_at", "created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = _iso(out[key])
    out["origin"] = str(out["origin"])
    out["light"] = str(out["light"])
    out["status"] = str(out["status"])
    if out.get("intent") is not None:
        out["intent"] = str(out["intent"])
    return out


def status_filter(value: str | None) -> tuple[str, tuple]:
    """The WHERE clause for a queue tab. 'open' is the default view."""
    if value in (None, "", "open"):
        placeholders = ", ".join(["%s"] * len(OPEN_STATUSES))
        return f"status IN ({placeholders})", OPEN_STATUSES
    if value == "all":
        return "1 = 1", ()
    if value not in STATUSES:
        raise ValueError(f"unknown status filter '{value}'")
    return "status = %s", (value,)


async def create_case(
    *,
    origin: str,
    message: str,
    light: str,
    reason: str,
    contact: str | None = None,
    booking_reference: str | None = None,
    booking_status: str | None = None,
    conversation_id: str | None = None,
    intent: str | None = None,
    urgency: float | None = None,
    mood: float | None = None,
    send_now: float | None = None,
    open_key: str | None = None,
) -> int | None:
    """Insert one case. Returns its id, or None when `open_key` was already taken.

    None is the normal, expected outcome of a replayed message or a repeated check, not
    an error: the caller wanted "at most one".
    """
    if origin not in ORIGINS:
        raise ValueError(f"unknown origin '{origin}'")
    if light not in LIGHTS:
        raise ValueError(f"unknown light '{light}'")

    async with db.cursor() as cur:
        affected = await cur.execute(
            """
            INSERT INTO cases (
                origin, contact, message, booking_reference, booking_status,
                conversation_id, intent, urgency, mood, send_now, light, reason, status,
                open_key
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'new',%s)
            ON DUPLICATE KEY UPDATE id = id
            """,
            (
                origin,
                contact,
                message,
                booking_reference,
                booking_status,
                conversation_id,
                intent,
                urgency,
                mood,
                send_now,
                light,
                reason,
                open_key,
            ),
        )
        if affected == 0:
            # The unique open_key was already present; nothing was written.
            return None
        return int(cur.lastrowid)


async def list_cases(status: str | None = None) -> list[dict]:
    where, args = status_filter(status)
    rows = await db.fetch_all(
        f"SELECT {_COLUMNS} FROM cases WHERE {where} {_ORDER}",
        args,
    )
    return [_row(r) for r in rows]


async def get_case(case_id: int) -> dict | None:
    row = await db.fetch_one(
        f"SELECT {_COLUMNS} FROM cases WHERE id = %s", (case_id,)
    )
    return _row(row) if row else None


async def set_status(case_id: int, status: str) -> dict | None:
    """Move a case's status. Returns the updated case, or None if there is no such case.

    Resolving stamps `resolved_at`; moving back to a working state clears it, so the
    retention clock only runs while a case is actually resolved. `open_key` is left
    alone on purpose (see the module docstring).
    """
    if status not in STATUSES:
        raise ValueError(f"unknown status '{status}'")

    existing = await db.fetch_one("SELECT id FROM cases WHERE id = %s", (case_id,))
    if existing is None:
        return None

    if status == "resolved":
        await db.execute(
            "UPDATE cases SET status = %s, resolved_at = %s WHERE id = %s",
            (status, chat.service_now(), case_id),
        )
    else:
        await db.execute(
            "UPDATE cases SET status = %s, resolved_at = NULL WHERE id = %s",
            (status, case_id),
        )
    return await get_case(case_id)


async def get_case_by_open_key(open_key: str) -> dict | None:
    """The case a dedupe key already produced, if any (used to attach a reminder outcome)."""
    row = await db.fetch_one(
        f"SELECT {_COLUMNS} FROM cases WHERE open_key = %s", (open_key,)
    )
    return _row(row) if row else None


async def set_contact(case_id: int, contact: str | None,
                      booking_reference: str | None = None) -> dict | None:
    """Fill in a case's contact details, and optionally the booking it turned out to be.

    Only ever fills, never clears: a later message that happens to contain nothing must
    not wipe what an earlier one told us.
    """
    sets = ["contact = COALESCE(%s, contact)"]
    args: list = [contact]
    if booking_reference:
        sets.append("booking_reference = COALESCE(%s, booking_reference)")
        args.append(booking_reference)
    args.append(case_id)
    await db.execute(f"UPDATE cases SET {', '.join(sets)} WHERE id = %s", tuple(args))
    return await get_case(case_id)


async def open_case_for_conversation(conversation_id: str) -> dict | None:
    """The newest unresolved chat case in a conversation, if there is one.

    A later message's booking reference or number belongs on the case the conversation
    already raised, not on a second one. Resolved cases are excluded: staff closed it, so
    a new detail should not quietly reopen it.
    """
    if not conversation_id:
        return None
    row = await db.fetch_one(
        f"""
        SELECT {_COLUMNS} FROM cases
        WHERE conversation_id = %s AND origin = 'chat' AND status <> 'resolved'
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """,
        (conversation_id,),
    )
    return _row(row) if row else None


async def set_reminder(case_id: int, state: str, error: str | None) -> None:
    """Record what happened to the acknowledgement/arrival reminder for one case.

    Kept apart from `notify_state`, which is the owner's RED-case alert; both can be set
    on one case and they mean different things.
    """
    await db.execute(
        "UPDATE cases SET reminder_state = %s, reminder_error = %s WHERE id = %s",
        (state, error, case_id),
    )


async def set_notify(case_id: int, state: str, error: str | None) -> None:
    """Record what happened to the owner email for one case."""
    await db.execute(
        "UPDATE cases SET notify_state = %s, notify_error = %s WHERE id = %s",
        (state, error, case_id),
    )


async def prune_resolved(days: int = RETENTION_DAYS) -> int:
    """Delete cases resolved more than `days` ago. Returns how many were removed."""
    cutoff = chat.service_now() - timedelta(days=days)
    return await db.execute(
        "DELETE FROM cases WHERE status = 'resolved' AND resolved_at < %s",
        (cutoff,),
    )

async def set_draft(case_id: int, state: str, reply: str | None = None, note: str | None = None) -> None:
    """The triage crew's draft for a customer message (6 Dec 2026)."""
    await db.execute(
        "UPDATE cases SET draft_state = %s, draft_reply = %s, draft_note = %s WHERE id = %s",
        (state, reply, (note or "")[:300] or None, case_id),
    )


async def recent_messages(booking_reference: str, role: str, since: datetime) -> int:
    """How many booking-page messages this person sent since `since` (a spam brake)."""
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM cases WHERE origin = 'ack' AND booking_reference = %s "
        "AND open_key LIKE %s AND created_at >= %s",
        (booking_reference, f"msg:{role}:%", since),
    )
    return int((row or {}).get("n") or 0)
