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

from starlette.concurrency import run_in_threadpool

import cases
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


def should_store(result: triage.Triage) -> bool:
    """The one place that decides whether a chat message becomes a case."""
    return result.available and result.light in ("RED", "AMBER")


async def record(
    message: str,
    *,
    conversation_id: str | None = None,
    phone: str | None = None,
    booking_reference: str | None = None,
    booking_draft_complete: bool = False,
) -> int | None:
    """Triage one chat message and, if it warrants one, save a case.

    Returns the case id, or None when nothing was stored (GREEN, unavailable triage, or a
    replay). Never raises: the caller is a background task on a response already sent.
    """
    try:
        # Jev is called with `urllib`, which blocks. Run it in the threadpool: an async
        # background task that blocks the event loop would stall every other request for
        # as long as Jev takes (measured: a 5 s Jev made an unrelated chat request wait
        # 5 s). The database write below stays on the loop, because the asyncmy pool's
        # connections belong to it.
        result = await run_in_threadpool(
            triage.triage,
            message,
            booking_draft_complete=booking_draft_complete,
        )
        if not should_store(result):
            return None
        case_id = await cases.create_case(
            origin=ORIGIN,
            contact=(phone or "").strip() or None,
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
        if case_id is not None:
            # Already in a background task, so this waits on nobody's request.
            await notify.notify_red(await cases.get_case(case_id))
        return case_id
    except Exception:          # noqa: BLE001 — a background task must not raise
        log.warning("chat triage failed for a message; nothing stored", exc_info=True)
        return None