"""Booking confirmation: once a booking is confirmed and has a driver, tell both people.

Added 2 Dec 2026, to match Power Automate's "Send Booking Confirmation And Placard". Before
this, pressing Confirm on the dispatch board changed the status and sent nothing, so the
driver and the passenger heard nothing until the T-60 reminder.

  * passenger — "your booking is confirmed", with the driver's name, phone and car
  * driver    — "you have a new job", with the passenger's name, phone, flight and notes

Each person is told once, recorded in `booking_reminders` as `conf_driver` /
`conf_passenger` (email) and `wa_conf_driver` / `wa_conf_passenger` (WhatsApp, ticked off by
staff), the same once-only claim the reminders use. A new driver is a new person: the
driver's two rows are released on reassignment so the new driver is told too. A person with
no email on file is not claimed, so adding the address later still sends it on the next
check or save.

Sent from two places: straight after Confirm or Save on the dispatch board, and on every
5-minute check, which picks up anything the first missed.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

import acks
import db
import notify
import reminder_log
import reminders
import whatsapp

log = logging.getLogger(__name__)

KIND = "confirm"
ROLES = ("driver", "passenger")
STATUSES = ("confirmed", "in_progress")
# Only trips still ahead; a stale confirmation for a past trip is noise.
AHEAD = timedelta(days=60)


def email_kind(role: str) -> str:
    return f"conf_{role}"[:16]


def whatsapp_kind(role: str) -> str:
    return f"wa_conf_{role}"[:16]


def ready(booking: dict) -> bool:
    """Confirmed (or under way) and a driver is assigned. Pure."""
    return (booking.get("status") in STATUSES
            and bool((booking.get("driver_name") or "").strip()))


def _contact(booking: dict, role: str, field: str) -> str | None:
    key = {"email": {"driver": "driver_email", "passenger": "customer_email"},
           "phone": {"driver": "driver_phone", "passenger": "customer_phone"}}[field][role]
    value = (booking.get(key) or "").strip()
    return value or None


def _trip_lines(booking: dict) -> list[str]:
    lines = [reminders._booking_lines(booking)]
    for key, label in (("second_destination", "Then:    "), ("third_destination", "Then:    ")):
        if booking.get(key):
            lines.append(f"{label}{booking[key]}")
    if booking.get("flight_number"):
        lines.append(f"Flight:   {booking['flight_number']}")
    if booking.get("passengers"):
        lines.append(f"Passengers: {booking['passengers']}")
    return lines


_CHARGES = re.compile(r"\s*Charges:.*?(?:Chat total S\$[\d,]+(?:\.\d+)?\.?|$)", re.S)


def driver_notes(notes: str | None) -> str:
    """The booking note without the customer's price breakdown.

    A chat booking's note carries the charges and the chat total; the driver needs the stops,
    children's ages and requests, not what the customer is paying.
    """
    text = _CHARGES.sub("", notes or "").strip()
    return re.sub(r"\s{2,}", " ", text)


def body(booking: dict, role: str, link: str) -> str:
    lines = _trip_lines(booking)
    if role == "passenger":
        driver_phone = _contact(booking, "driver", "phone")
        head = "Your booking is confirmed."
        extra = [f"Driver phone: {driver_phone}"] if driver_phone else []
        action = ("Your booking page, where you can acknowledge the trip and update your "
                  f"details:\n{link}")
        close = ("We will remind you 60 and 15 minutes before pickup. If anything changes, "
                 "WhatsApp or WeChat us.")
    else:
        head = "You have a new job."
        extra = [f"Passenger: {booking.get('customer_name') or '—'}"]
        if _contact(booking, "passenger", "phone"):
            extra.append(f"Passenger phone: {_contact(booking, 'passenger', 'phone')}")
        notes = driver_notes(booking.get("notes"))
        if notes:
            extra.append(f"Notes: {notes}")
        action = f"Please acknowledge the job here:\n{link}"
        close = ("You will get a reminder 60 and 15 minutes before pickup. If you cannot do "
                 "this job, press \"I can't do this job\" on the page above.")
    return "\n".join([head, "", *lines, *extra, "", action, "",
                      reminders._details_line(link, role).strip(), "", close, "",
                      "— Nanyang Limousine", ""])


def subject(booking: dict, role: str) -> str:
    reference = booking.get("reference") or ""
    if role == "driver":
        return f"New job {reference}"
    return f"Booking confirmed {reference}"


def whatsapp_text(booking: dict, role: str, link: str) -> str:
    first = ("Your booking is confirmed." if role == "passenger" else "You have a new job.")
    who = []
    if role == "passenger":
        who.append(f"Driver: {booking.get('driver_name')}")
        if _contact(booking, "driver", "phone"):
            who.append(f"Driver phone: {_contact(booking, 'driver', 'phone')}")
        if booking.get("driver_plate"):
            who.append(f"Car: {booking['driver_plate']}")
    else:
        who.append(f"Passenger: {booking.get('customer_name') or '—'}")
        if _contact(booking, "passenger", "phone"):
            who.append(f"Passenger phone: {_contact(booking, 'passenger', 'phone')}")
        if booking.get("flight_number"):
            who.append(f"Flight: {booking['flight_number']}")
    return "\n".join([
        f"Nanyang Limousine — booking {booking.get('reference') or ''}",
        first,
        f"Pickup {whatsapp._when(booking['pickup_at'])} (Singapore time)",
        f"At {booking.get('pickup_location') or '—'}",
        *who,
        f"{'Acknowledge' if role == 'driver' else 'Your booking'}: {link}",
    ])


async def _send_email(booking: dict, role: str, address: str, link: str) -> str | None:
    """Send one confirmation. Returns an error text, or None when it went."""
    configured = notify.config()
    if configured is None:
        return "email is not configured (GMAIL_USER / GMAIL_APP_PASSWORD, or the MAIL_SMTP_* settings)"
    user, password, _owner = configured
    message = EmailMessage()
    message["From"] = user
    message["To"] = address
    message["Subject"] = subject(booking, role)
    message.set_content(body(booking, role, link))
    try:
        await run_in_threadpool(notify._send, user, password, message)
    except Exception as exc:          # noqa: BLE001
        return notify._redact(f"{role}: {type(exc).__name__}: {exc}", password)
    return None


async def send(booking: dict, base_url: str | None, now: datetime) -> list[str]:
    """Email each person not yet told. Never raises. Returns the roles emailed."""
    if not ready(booking) or not base_url:
        return []
    booking_id = int(booking.get("booking_id") or booking["id"])
    sent: list[str] = []
    try:
        tokens = await acks.ensure_tokens(booking_id)
        for role in ROLES:
            address = _contact(booking, role, "email")
            if address is None or role not in tokens:
                continue                       # not claimed: adding the address later still sends
            kind = email_kind(role)
            if not await reminder_log.claim(booking_id, kind, now):
                continue                       # already told
            error = await _send_email(booking, role, address, f"{base_url}/ack/{tokens[role]}")
            await reminder_log.record(booking_id, kind,
                                      reminder_log.STATE_FAILED if error else reminder_log.STATE_SENT,
                                      error)
            if not error:
                sent.append(role)
    except Exception:                          # noqa: BLE001 — a confirmation never breaks a save
        log.warning("booking confirmation failed for booking %s", booking_id, exc_info=True)
    return sent


async def release_driver(booking_id: int) -> None:
    """A new driver has not been told: forget that the old one was."""
    for kind in (email_kind("driver"), whatsapp_kind("driver")):
        await db.execute("DELETE FROM booking_reminders WHERE booking_id = %s AND kind = %s",
                         (booking_id, kind))


async def release_driver_email(booking_id: int) -> None:
    """The driver's email address changed: the confirmation sent (or failed) to the old
    address does not count, so the next save or check emails the new one. WhatsApp is kept,
    because the phone number did not change."""
    await db.execute("DELETE FROM booking_reminders WHERE booking_id = %s AND kind = %s",
                     (booking_id, email_kind("driver")))


async def candidates(now: datetime) -> list[dict]:
    """Confirmed bookings with a driver, still ahead, for the check and the WhatsApp list."""
    rows = await db.fetch_all(
        """
        SELECT b.*, b.id AS booking_id
        FROM bookings b
        WHERE b.status IN ('confirmed', 'in_progress')
          AND b.driver_name IS NOT NULL AND b.driver_name <> ''
          AND b.pickup_at >= %s AND b.pickup_at < %s
        ORDER BY b.pickup_at
        """,
        (now, now + AHEAD),
    )
    return [dict(r) for r in rows]


async def run(now: datetime, base_url: str | None) -> int:
    """The check's pass: send any confirmation still owed. Returns how many were emailed."""
    count = 0
    for booking in await candidates(now):
        count += len(await send(booking, base_url, now))
    return count
