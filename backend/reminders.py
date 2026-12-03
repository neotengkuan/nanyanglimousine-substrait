"""The acknowledgement reminders: who gets mailed, when, and what happens if it fails.

Two kinds, matching the two check rules:

  * `ack`     — at T-60 min, each of the driver and the passenger is emailed their own
                acknowledgement link. Only the roles whose acknowledgement is still
                missing are mailed: reminding someone who already confirmed is noise, and
                is how people learn to ignore these.
  * `arrival` — at T-15 min, the driver is emailed the arrival link.

**These are requests, not escalations.** The case for a missing acknowledgement opens at
T-45 and the case for a missing arrival opens at pickup, each a 15-minute grace after the
request. A busy driver gets ten minutes before anyone is told about it.

This module only builds and sends the mail; `checks` decides when each is due and
`reminder_log` keeps the record. "Never the same reminder twice" is that record: one row
per booking and kind, claimed with an INSERT so two overlapping runs send once between
them. The claim is made before sending and survives a failed send — retrying a broken
mailer every five minutes is the duplicate blast the rule exists to prevent. The failure is
recorded, and the case inherits it when it opens, so staff still see it.

A person with no email address on file is not mailed and is not claimed, so adding the
address later still gets the reminder on the next check.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

import acks
import notify

log = logging.getLogger(__name__)

KIND_ACK = "ack"
KIND_ARRIVAL = "arrival"
# After the trip (2 Dec 2026): 1 to 5 stars and a message, to the driver and the passenger.
KIND_FEEDBACK = "feedback"

# Displayed in front of the pickup time; the booking itself carries no timezone.
SERVICE_TZ_LABEL = "SGT (UTC+8)"


@dataclass(frozen=True)
class Recipient:
    role: str            # "driver" | "passenger"
    email: str
    token: str


@dataclass(frozen=True)
class Outcome:
    attempted: list[str]           # roles an email was actually attempted for
    skipped: list[str]             # roles with no address on file
    failed: bool
    error: str | None


def _when(pickup_at: datetime | str) -> str:
    if isinstance(pickup_at, datetime):
        return pickup_at.strftime("%Y-%m-%d %H:%M")
    return str(pickup_at).replace("T", " ")[:16]


def _vehicle_name(vehicle_key: str | None) -> str:
    if not vehicle_key:
        return ""
    import knowledge

    vehicle = knowledge.vehicle(vehicle_key)
    return vehicle["name"] if vehicle else str(vehicle_key)


def _booking_lines(booking: dict) -> str:
    lines = [
        f"Booking:  {booking.get('reference')}",
        f"Pickup:   {_when(booking['pickup_at'])} {SERVICE_TZ_LABEL}",
        f"From:     {booking.get('pickup_location') or '—'}",
    ]
    if booking.get("dropoff_location"):
        lines.append(f"To:       {booking['dropoff_location']}")
    vehicle = _vehicle_name(booking.get("vehicle_key"))
    if vehicle:
        lines.append(f"Vehicle:  {vehicle}")
    if booking.get("driver_name"):
        lines.append(f"Driver:   {booking['driver_name']}")
    if booking.get("driver_plate"):
        lines.append(f"Car:      {booking['driver_plate']}")
    return "\n".join(lines)


def _details_line(link: str, role: str = "passenger") -> str:
    # The same token opens the details form on the acknowledgement page. A driver's form has a
    # car plate, not a flight.
    what = "phone, email or car plate" if role == "driver" else "phone, email or flight"
    return f"Changed {what}? Update your details here:\n{link}#details\n\n"


def ack_body(booking: dict, role: str, link: str) -> str:
    if role == "driver":
        who = "You have a pickup to confirm."
    else:
        who = "Your chauffeur pickup is coming up."
    return (
        f"{who}\n\n"
        f"{_booking_lines(booking)}\n\n"
        f"Please acknowledge it here:\n{link}\n\n"
        f"{_details_line(link, role)}"
        f"Go to the pickup point at the time above. If anything has changed, reply to "
        f"this email or WhatsApp us.\n\n"
        f"— Nanyang Limousine\n"
    )


def arrival_body(booking: dict, link: str, role: str = "driver") -> str:
    """Sent at T-15 to both. Each presses "I've arrived" only once they are actually there."""
    if role == "driver":
        first = "Your pickup is in 15 minutes. When you reach the pickup point, press \"I've arrived\"."
        late = "If you are running late, tell the office as soon as you know."
    else:
        first = ("Your chauffeur is on the way. When you reach the pickup point, press \"I've "
                 "arrived\" so your driver knows you are there.")
        late = "If you are running late, please WhatsApp us so your driver can wait."
    return (
        f"{first}\n\n"
        f"{_booking_lines(booking)}\n\n"
        f"Press \"I've arrived\" here:\n{link}\n\n"
        f"{_details_line(link, role)}"
        f"{late}\n\n"
        f"— Nanyang Limousine\n"
    )


def feedback_body(booking: dict, link: str, role: str = "passenger") -> str:
    """After the trip: 1 to 5 stars and a message."""
    ask = ("How was your trip with us?" if role == "passenger"
           else "How did this trip go? Your feedback helps the office plan better.")
    return (
        f"{ask} Please rate it from 1 to 5 stars and leave a message if you like.\n\n"
        f"{_booking_lines(booking)}\n\n"
        f"Rate the trip here:\n{link}\n\n"
        f"Thank you.\n— Nanyang Limousine\n"
    )


def subjects(booking: dict, kind: str, role: str | None = None) -> str:
    reference = booking.get("reference") or ""
    if kind == KIND_ARRIVAL:
        return f"Arrival confirmation for {reference}"
    if kind == KIND_FEEDBACK:
        return f"How was your trip? {reference}"
    if role == "driver":
        return f"Confirm your pickup {reference}"
    return f"Your pickup {reference} — please confirm"


async def _build_recipients(booking: dict, kind: str) -> list[Recipient]:
    """Who to mail for this reminder, each with their own token. Mints tokens if needed."""
    tokens = await acks.ensure_tokens(int(booking["booking_id"]))
    return [
        Recipient(role=role, email=email.strip(), token=tokens[role])
        for role, email in recipients_wanted(booking, kind)
        if email and email.strip() and role in tokens
    ]


def _recipients_wanted_all(booking: dict, kind: str) -> list[tuple[str, str | None]]:
    """(role, address-or-None) for everyone this reminder concerns. Pure.

    Used by the caller to tell "nothing to do" from "nothing we could do": a booking whose
    driver has no address is a skip that should be visible, not silence.
    """
    if kind == KIND_ARRIVAL:
        out = []
        if booking.get("driver_arrived_at") is None:
            out.append(("driver", booking.get("driver_email")))
        if booking.get("passenger_arrived_at") is None:
            out.append(("passenger", booking.get("customer_email")))
        return out
    if kind == KIND_FEEDBACK:
        out = []
        if booking.get("driver_rated_at") is None:
            out.append(("driver", booking.get("driver_email")))
        if booking.get("passenger_rated_at") is None:
            out.append(("passenger", booking.get("customer_email")))
        return out
    out = []
    if booking.get("driver_acked_at") is None:
        out.append(("driver", booking.get("driver_email")))
    if booking.get("passenger_acked_at") is None:
        out.append(("passenger", booking.get("customer_email")))
    return out


async def send(booking: dict, kind: str, base_url: str) -> Outcome:
    """Send one reminder if it is due and possible. Never raises.

    Returns what happened, so the caller can stamp the booking and report it.
    """
    wanted = recipients_wanted(booking, kind)
    if not wanted:
        return Outcome(attempted=[], skipped=[], failed=False, error=None)

    skipped = [role for role, email in wanted if not (email or "").strip()]
    recipients = await _build_recipients(booking, kind)
    if not recipients:
        return Outcome(attempted=[], skipped=skipped, failed=False, error=None)

    configured = notify.config()
    if configured is None:
        return Outcome(
            attempted=[r.role for r in recipients], skipped=skipped, failed=True,
            error="email is not configured (GMAIL_USER / GMAIL_APP_PASSWORD, or the MAIL_SMTP_* settings)",
        )

    user, password, _owner = configured
    errors: list[str] = []
    for recipient in recipients:
        link = f"{base_url}/ack/{recipient.token}"
        message = EmailMessage()
        message["From"] = user
        message["To"] = recipient.email
        message["Subject"] = subjects(booking, kind, recipient.role)
        if kind == KIND_ARRIVAL:
            message.set_content(arrival_body(booking, link, recipient.role))
        elif kind == KIND_FEEDBACK:
            message.set_content(feedback_body(booking, link, recipient.role))
        else:
            message.set_content(ack_body(booking, recipient.role, link))
        try:
            await run_in_threadpool(notify._send, user, password, message)
        except Exception as exc:       # noqa: BLE001 — one recipient's failure is not another's
            raw = f"{type(exc).__name__}: {exc}"
            # One redaction, applied to the assembled message rather than the parts
            # (a per-part slice could cut the password in half and leave it readable).
            errors.append(notify._redact(f"{recipient.role}: {raw}", password))

    return Outcome(
        attempted=[r.role for r in recipients],
        skipped=skipped,
        failed=bool(errors),
        error=notify._redact("; ".join(errors), password) if errors else None,
    )


def recipients_wanted(booking: dict, kind: str) -> list[tuple[str, str | None]]:
    """Everyone this reminder concerns, minus a driver who has said "unable" (their RED case is
    the follow-up; reminding them again is noise). Feedback after the trip still goes to all."""
    out = _recipients_wanted_all(booking, kind)
    if kind != "feedback" and booking.get("driver_response") == "unable":
        out = [(role, contact) for role, contact in out if role != "driver"]
    return out
