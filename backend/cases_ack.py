"""Acknowledgement feedback → a case, when it earns one.

Unlike chat, feedback is a request to be looked at, so an unavailable triage still saves
the case, as AMBER "triage unavailable" (DL6). The acknowledgement itself is always
recorded first: a slow or broken Jev must never cost the customer their acknowledgement.
"""
from __future__ import annotations

import hashlib
import logging

import cases
import notify
import triage

log = logging.getLogger(__name__)

ORIGIN = "ack"


def open_key(booking_id: int, role: str, feedback: str) -> str:
    digest = hashlib.sha256(feedback.strip().encode("utf-8")).hexdigest()[:16]
    return f"ack:{booking_id}:{role}:{digest}"


async def record_feedback(
    *,
    booking_id: int,
    role: str,
    reference: str,
    contact: str | None,
    feedback: str,
) -> "triage.Triage | None":
    """Triage one piece of feedback and save a case if it is AMBER or RED.

    An unavailable triage is saved too (as AMBER); only GREEN and empty feedback are
    dropped. Never raises into the caller: the acknowledgement is already recorded by the
    time this runs, and a case is the lesser record.

    Returns the Triage that decided it (so the caller can record the light on the
    acknowledgement row), or None when nothing was kept.
    """
    text = feedback.strip()
    if not text:
        return None
    try:
        result = triage.triage(text, timeout=triage.BROWSER_TIMEOUT)
        if result.available and result.light not in ("RED", "AMBER"):
            return None
        case_id = await cases.create_case(
            origin=ORIGIN,
            contact=contact,
            message=text,
            booking_reference=reference,
            intent=result.intent,
            urgency=result.urgency,
            mood=result.mood,
            send_now=result.send_now,
            light=result.light,
            reason=result.reason,
            open_key=open_key(booking_id, role, text),
        )
        if case_id is not None:
            await notify.notify_red(await cases.get_case(case_id))
        return result
    except Exception:          # noqa: BLE001 — the ack is recorded; a case is best effort
        log.warning("ack feedback triage failed; the acknowledgement was recorded", exc_info=True)
        return None