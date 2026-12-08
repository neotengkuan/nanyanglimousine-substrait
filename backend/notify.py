"""Outgoing email: the owner alert on a RED case, and the acknowledgement reminders.

Both go through Gmail SMTP with an App Password, or through Amazon SES from the company's own
domain when the MAIL_SMTP_* settings are present (see below). One module, because there is one sender:
`GMAIL_USER` is the Gmail account that authenticates, and it is also where the owner alert
goes unless `OWNER_EMAIL` says otherwise.

Nothing here is allowed to be load-bearing. The case exists before an alert runs and
remains whatever happens; a reminder is a courtesy on top of the acknowledgement check,
and its failure is recorded for staff rather than raised. The App Password must never
appear in a stored error, which staff can read.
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

# 3 Dec 2026: a second way to send, through Amazon SES (Simple Email Service) from the
# company's own domain, e.g. bookings@nanyanglimousine.com. Gmail app passwords stop working
# whenever the Gmail password changes; SES SMTP credentials do not. When MAIL_SMTP_USER and
# MAIL_SMTP_PASSWORD are set, they win, and Gmail is not used:
#   MAIL_SMTP_HOST      email-smtp.us-east-1.amazonaws.com (the SES region's SMTP endpoint)
#   MAIL_SMTP_PORT      465 (implicit TLS), the default
#   MAIL_SMTP_USER      the SES SMTP user name (not an email address)
#   MAIL_SMTP_PASSWORD  the SES SMTP password (secret)
#   MAIL_FROM           bookings@nanyanglimousine.com, on the verified domain; shown to
#                       customers as "Nanyang Limousine <bookings@…>"
#   MAIL_REPLY_TO       where replies go, e.g. nanyanglimousine@gmail.com (optional)


def _ses() -> dict | None:
    user = (os.getenv("MAIL_SMTP_USER") or "").strip()
    password = (os.getenv("MAIL_SMTP_PASSWORD") or "").strip()
    sender = (os.getenv("MAIL_FROM") or "").strip()
    if not (user and password and sender):
        return None
    if "<" not in sender:
        sender = f"Nanyang Limousine <{sender}>"
    return {
        "host": (os.getenv("MAIL_SMTP_HOST") or "email-smtp.us-east-1.amazonaws.com").strip(),
        "port": int((os.getenv("MAIL_SMTP_PORT") or "465").strip() or 465),
        "user": user, "password": password, "sender": sender,
    }


def provider() -> str:
    """'ses', 'gmail' or 'none', for the email test and the logs."""
    if _ses():
        return "ses"
    return "gmail" if config() else "none"

STATE_SENT = "sent"
STATE_SKIPPED = "skipped"
STATE_FAILED = "failed"


def config() -> tuple[str, str, str] | None:
    """(user, password, owner_recipient), or None when email is not configured.

    `GMAIL_USER` is the account that authenticates. The owner alert goes to
    `OWNER_EMAIL` when set (so a class demo can send from a Gmail account to a different
    inbox), otherwise to `GMAIL_USER` itself.
    """
    ses = _ses()
    if ses:
        # The first item is what every message puts in From; _send logs in with the SES user.
        owner = ((os.getenv("OWNER_EMAIL") or "").strip()
                 or (os.getenv("GMAIL_USER") or "").strip() or ses["sender"])
        return ses["sender"], ses["password"], owner
    user = (os.getenv("GMAIL_USER") or "").strip()
    password = (os.getenv("GMAIL_APP_PASSWORD") or "").strip()
    if not user or not password:
        return None
    owner = (os.getenv("OWNER_EMAIL") or "").strip() or user
    return user, password, owner


def body(case: dict) -> str:
    return (
        f"A case needs a person now.\n\n"
        f"Light:    {case.get('light')}\n"
        f"Origin:   {case.get('origin')}\n"
        f"Reference:{(' ' + case['booking_reference']) if case.get('booking_reference') else ' —'}\n"
        f"Contact:  {case.get('contact') or '—'}\n"
        f"Reason:   {case.get('reason')}\n\n"
        f"Message:\n{case.get('message')}\n\n"
        f"Open the queue: {queue_link()}\n"
    )


def queue_link() -> str:
    """A full, tappable link to the case queue (the bare path in the email was not clickable)."""
    base = (os.getenv("APP_BASE_URL") or "https://book.nanyanglimousine.com").strip().rstrip("/")
    return f"{base}/admin/cases"


# Below this many characters a "fragment of the password" is more likely to be ordinary
# text than a leak, so masking only starts here.
_MIN_FRAGMENT = 8


def _redact(text: str, secret: str | None) -> str:
    """Strip the app password from anything that will be stored or logged.

    Order matters: replace, *then* truncate. Cutting first could leave a readable piece
    of the password at the tail.

    A second pass catches the common partial-echo shape — an exception whose message
    ends with the first N characters of the credential — by masking a surviving prefix
    of the secret at the end of the text. It does not try to find fragments in the
    middle of a sentence: over-masking ordinary error text would hide the actual cause.
    """
    if not secret:
        return text[:300]

    text = text.replace(secret, "***")

    # A truncated echo usually arrives quoted — "auth said 'abcd efgh'" — so look through
    # any trailing punctuation and whitespace before deciding what the tail is.
    body = text.rstrip(" \t\r\n'\".,;:()[]")
    tail_start = len(body)
    for size in range(min(len(secret) - 1, 64), _MIN_FRAGMENT - 1, -1):
        if body.endswith(secret[:size]):
            text = body[: tail_start - size] + "***" + text[tail_start:]
            break
    return text[:300]


def plain_address(address: str) -> str:
    """8 Dec 2026: an address as Amazon SES checks it. SES compares verified addresses letter
    for letter, so "Darrenneotk@gmail.com" was refused although darrenneotk@gmail.com is
    verified. Mailboxes ignore case in practice, so every address goes out in small letters."""
    return ",".join(part.strip().lower() for part in str(address or "").split(",") if part.strip())


def _send(owner: str, password: str, message: EmailMessage) -> None:
    if message.get("To"):
        to = plain_address(message["To"])
        del message["To"]
        message["To"] = to
    ses = _ses()
    if ses:
        reply_to = (os.getenv("MAIL_REPLY_TO") or "").strip()
        if reply_to and "Reply-To" not in message:
            message["Reply-To"] = reply_to
        if ses["port"] == 587:
            # 8 Dec 2026: DreamHost's own mail server (smtp.dreamhost.com) takes 587 with STARTTLS.
            with smtplib.SMTP(ses["host"], 587, timeout=TIMEOUT) as smtp:
                smtp.starttls()
                smtp.login(ses["user"], ses["password"])
                smtp.send_message(message)
            return
        with smtplib.SMTP_SSL(ses["host"], ses["port"], timeout=TIMEOUT) as smtp:
            smtp.login(ses["user"], ses["password"])
            smtp.send_message(message)
        return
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

    user, password, owner = configured
    message = EmailMessage()
    message["From"] = user
    message["To"] = owner
    message["Subject"] = f"[Nanyang] RED case: {case.get('booking_reference') or case.get('origin')}"
    message.set_content(body(case))

    try:
        # smtplib blocks; run it in the threadpool so a slow Gmail does not hold the event
        # loop for every other request (the same trap the Jev call had).
        await run_in_threadpool(_send, user, password, message)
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