"""Email the owner when a RED case is created. A courtesy, never a dependency.

The case exists before this runs and remains whatever happens here: the send is a
background task, its failure is recorded on the case row (`notify_state`,
`notify_error`), and nothing about it can fail the request that created the case.

Gmail SMTP with an App Password, not the account password — the secret is
`GMAIL_APP_PASSWORD` and it must never appear in `notify_error`, which staff can read.
"""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

import cases

log = logging.getLogger(__name__)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465          # implicit TLS
TIMEOUT = 10

STATE_SENT = "sent"
STATE_SKIPPED = "skipped"
STATE_FAILED = "failed"


def config() -> tuple[str, str] | None:
    """(owner, password), or None when the feature is not configured."""
    owner = (os.getenv("OWNER_EMAIL") or "").strip()
    password = (os.getenv("GMAIL_APP_PASSWORD") or "").strip()
    if not owner or not password:
        return None
    return owner, password


def body(case: dict) -> str:
    return (
        f"A case needs a person now.\n\n"
        f"Light:    {case.get('light')}\n"
        f"Origin:   {case.get('origin')}\n"
        f"Reference:{(' ' + case['booking_reference']) if case.get('booking_reference') else ' —'}\n"
        f"Contact:  {case.get('contact') or '—'}\n"
        f"Reason:   {case.get('reason')}\n\n"
        f"Message:\n{case.get('message')}\n\n"
        f"Open the queue: /admin/cases\n"
    )


def _redact(text: str, secret: str | None) -> str:
    """Strip the app password from anything that will be stored or logged."""
    if secret:
        text = text.replace(secret, "***")
    return text[:300]


def _send(owner: str, password: str, message: EmailMessage) -> None:
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT) as smtp:
        smtp.login(owner, password)
        smtp.send_message(message)


async def notify_red(case: dict) -> None:
    """Send (or record why not) for one RED case. Never raises."""
    if case.get("light") != "RED":
        return
    configured = config()
    if configured is None:
        await _record(case["id"], STATE_SKIPPED, None)
        return

    owner, password = configured
    message = EmailMessage()
    message["From"] = owner
    message["To"] = owner
    message["Subject"] = f"[Nanyang] RED case: {case.get('booking_reference') or case.get('origin')}"
    message.set_content(body(case))

    try:
        # smtplib blocks; run it in the threadpool so a slow Gmail does not hold the event
        # loop for every other request (the same trap the Jev call had).
        await run_in_threadpool(_send, owner, password, message)
    except Exception as exc:       # noqa: BLE001 — the case is already safe
        detail = _redact(f"{type(exc).__name__}: {exc}", password)
        log.warning("owner email failed for case %s: %s", case.get("id"), detail)
        await _record(case["id"], STATE_FAILED, detail)
        return
    await _record(case["id"], STATE_SENT, None)


async def _record(case_id: int, state: str, error: str | None) -> None:
    try:
        await cases.set_notify(case_id, state, error)
    except Exception:              # noqa: BLE001 — a missing record must not crash anything
        log.warning("could not record notification state for case %s", case_id, exc_info=True)