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
import placard
import reminder_log
import reminders
import whatsapp

log = logging.getLogger(__name__)

KIND = "confirm"
# 5 Dec 2026: the passenger also hears at once when the booking arrives (pending), and when
# Confirm is pressed before a driver is chosen; the driver's details then follow separately.
RECEIVED = "recv_passenger"
EARLY = "conf_pass_early"
# The same two messages as ready-to-send WhatsApp: a "due" mark is made when the event happens
# (even for a customer with no email), and staff tick it off once sent.
WA_KINDS = {"received": ("wa_recv_due", "wa_recv_pass"), "early": ("wa_early_due", "wa_early_pass")}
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


def body(booking: dict, role: str, link: str, driver_update: bool = False) -> str:
    """The confirmation with the driver's details. `driver_update`: the passenger was already
    told the booking is confirmed (before a driver was chosen), so this one is about the driver."""
    lines = _trip_lines(booking)
    if role == "passenger":
        driver_phone = _contact(booking, "driver", "phone")
        head = ("Your driver is confirmed." if driver_update else "Your booking is confirmed.")
        extra = [f"Driver phone: {driver_phone}"] if driver_phone else []
        if booking.get("meet_and_greet"):
            extra.append(MEET_PASSENGER)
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
        if booking.get("meet_and_greet"):
            extra += ["", MEET_DRIVER, placard.link_from_ack(link)]
        action = f"Please acknowledge the job here:\n{link}"
        close = ("You will get a reminder 60 and 15 minutes before pickup. If you cannot do "
                 "this job, press \"I can't do this job\" on the page above.")
    return "\n".join([head, "", *lines, *extra, "", action, "",
                      reminders._details_line(link, role).strip(), "", close, "",
                      "— Nanyang Limousine", ""])


MEET_PASSENGER = ("Meet & Greet: your driver will wait in the arrival hall, just outside the "
                  "luggage belt, holding a placard with your name.")
MEET_DRIVER = ("Meet & Greet: wait in the arrival hall just outside the luggage belt with the "
               "passenger's name placard. Open it on your phone (turn it sideways) or print it:")


def subject(booking: dict, role: str, driver_update: bool = False) -> str:
    reference = booking.get("reference") or ""
    if role == "driver":
        return f"New job {reference}"
    if driver_update:
        return f"Your driver for {reference}"
    return f"Booking confirmed {reference}"


def _money(booking: dict) -> str | None:
    cents = booking.get("quoted_total_cents")
    if not cents:
        return None
    return f"{booking.get('currency') or 'SGD'} {int(cents) / 100:,.2f}".replace("SGD ", "S$")


def track_link(base_url: str, booking: dict) -> str:
    return f"{base_url}/track?ref={booking.get('reference') or ''}"


def received_subject(booking: dict) -> str:
    return f"Booking received {booking.get('reference') or ''} (pending confirmation)"


def received_body(booking: dict, link: str) -> str:
    """Sent the moment a booking arrives, so the customer is not left wondering."""
    total = _money(booking)
    return "\n".join([
        "Thank you, we have received your booking.",
        "It is pending confirmation. We will email you again as soon as it is confirmed.",
        "", *_trip_lines(booking), *([f"Quoted total: {total}"] if total else []), "",
        f"Check its status any time:\n{link}", "",
        "If anything changes, WhatsApp or WeChat us.", "",
        "— Nanyang Limousine", ""])


def early_subject(booking: dict) -> str:
    return f"Booking confirmed {booking.get('reference') or ''}"


def early_body(booking: dict, link: str) -> str:
    """Confirm pressed before a driver is chosen (common for advance bookings)."""
    return "\n".join([
        "Your booking is confirmed.", "", *_trip_lines(booking), "",
        "We will email your driver's name, phone number and car separately once a driver "
        "is assigned.", "",
        f"Your booking page, where you can acknowledge the trip and update your details:\n{link}",
        "", reminders._details_line(link, "passenger").strip(), "",
        "We will remind you 60 and 15 minutes before pickup. If anything changes, "
        "WhatsApp or WeChat us.", "",
        "— Nanyang Limousine", ""])


def whatsapp_text(booking: dict, role: str, link: str, driver_update: bool = False) -> str:
    first = (("Your driver is confirmed." if driver_update else "Your booking is confirmed.")
             if role == "passenger" else "You have a new job.")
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
        if booking.get("meet_and_greet"):
            who.append(f"Meet & Greet placard: {placard.link_from_ack(link)}")
    if role == "passenger" and booking.get("meet_and_greet"):
        who.append("Meet & Greet: your driver will hold a placard with your name in the arrival hall.")
    return "\n".join([
        f"Nanyang Limousine — booking {booking.get('reference') or ''}",
        first,
        f"Pickup {whatsapp._when(booking['pickup_at'])} (Singapore time)",
        f"At {booking.get('pickup_location') or '—'}",
        *who,
        f"{'Acknowledge' if role == 'driver' else 'Your booking'}: {link}",
    ])


def whatsapp_received_text(booking: dict, link: str) -> str:
    total = _money(booking)
    return "\n".join([
        f"Nanyang Limousine — booking {booking.get('reference') or ''}",
        "Thank you, we have received your booking. It is pending confirmation; "
        "we will message you again once it is confirmed.",
        f"Pickup {whatsapp._when(booking['pickup_at'])} (Singapore time)",
        f"At {booking.get('pickup_location') or '—'}",
        *([f"To {booking['dropoff_location']}"] if booking.get("dropoff_location") else []),
        *([f"Quoted total: {total}"] if total else []),
        f"Status: {link}",
    ])


def whatsapp_early_text(booking: dict, link: str) -> str:
    return "\n".join([
        f"Nanyang Limousine — booking {booking.get('reference') or ''}",
        "Your booking is confirmed. We will send your driver's name, phone and car "
        "once a driver is assigned.",
        f"Pickup {whatsapp._when(booking['pickup_at'])} (Singapore time)",
        f"At {booking.get('pickup_location') or '—'}",
        f"Your booking: {link}",
    ])


async def _mark_whatsapp_due(booking: dict, which: str, now: datetime) -> None:
    """Put the WhatsApp version of a passenger message on the list (once), if there is a phone."""
    if _contact(booking, "passenger", "phone") is None:
        return
    booking_id = int(booking.get("booking_id") or booking["id"])
    due, _sent = WA_KINDS[which]
    if await reminder_log.claim(booking_id, due, now):
        await reminder_log.record(booking_id, due, reminder_log.STATE_SKIPPED, "WhatsApp due")


async def _mail(address: str, subject_text: str, text: str, who: str) -> str | None:
    """Send one email. Returns an error text, or None when it went."""
    configured = notify.config()
    if configured is None:
        return "email is not configured (GMAIL_USER / GMAIL_APP_PASSWORD, or the MAIL_SMTP_* settings)"
    user, password, _owner = configured
    message = EmailMessage()
    message["From"] = user
    message["To"] = address
    message["Subject"] = subject_text
    message.set_content(text)
    try:
        await run_in_threadpool(notify._send, user, password, message)
    except Exception as exc:          # noqa: BLE001
        return notify._redact(f"{who}: {type(exc).__name__}: {exc}", password)
    return None


async def _send_email(booking: dict, role: str, address: str, link: str,
                      driver_update: bool = False) -> str | None:
    """Send one confirmation. Returns an error text, or None when it went."""
    return await _mail(address, subject(booking, role, driver_update),
                       body(booking, role, link, driver_update), role)


async def _once(booking_id: int, kind: str, now: datetime, address: str,
                subject_text: str, text: str) -> bool:
    """Claim, send, record: each passenger message goes once. True when it went."""
    if not await reminder_log.claim(booking_id, kind, now):
        return False
    error = await _mail(address, subject_text, text, "passenger")
    await reminder_log.record(booking_id, kind,
                              reminder_log.STATE_FAILED if error else reminder_log.STATE_SENT, error)
    return error is None


async def send_received(booking: dict, base_url: str | None, now: datetime) -> bool:
    """The 'we have your booking' email, straight after it arrives. Never raises."""
    try:
        if not base_url or booking.get("status") != "pending":
            return False
        await _mark_whatsapp_due(booking, "received", now)
        address = _contact(booking, "passenger", "email")
        if address is None:
            return False
        booking_id = int(booking.get("booking_id") or booking["id"])
        return await _once(booking_id, RECEIVED, now, address, received_subject(booking),
                           received_body(booking, track_link(base_url, booking)))
    except Exception:                          # noqa: BLE001 — never breaks taking a booking
        log.warning("booking-received email failed", exc_info=True)
        return False


async def _send_early(booking: dict, base_url: str, now: datetime) -> bool:
    booking_id = int(booking.get("booking_id") or booking["id"])
    if await reminder_log.get(booking_id, email_kind("passenger")):
        return False                           # already had the full confirmation
    await _mark_whatsapp_due(booking, "early", now)
    address = _contact(booking, "passenger", "email")
    if address is None:
        return False
    tokens = await acks.ensure_tokens(booking_id)
    if "passenger" not in tokens:
        return False
    return await _once(booking_id, EARLY, now, address, early_subject(booking),
                       early_body(booking, f"{base_url}/ack/{tokens['passenger']}"))


async def send(booking: dict, base_url: str | None, now: datetime) -> list[str]:
    """Email each person not yet told. Never raises. Returns the roles emailed."""
    if not base_url:
        return []
    if not ready(booking):
        # Confirmed but no driver yet: tell the passenger it is confirmed; driver details follow.
        if booking.get("status") in STATUSES:
            try:
                if await _send_early(booking, base_url, now):
                    return ["passenger"]
            except Exception:                  # noqa: BLE001
                log.warning("early confirmation failed", exc_info=True)
        return []
    booking_id = int(booking.get("booking_id") or booking["id"])
    sent: list[str] = []
    try:
        tokens = await acks.ensure_tokens(booking_id)
        early = bool(await reminder_log.get(booking_id, EARLY))
        for role in ROLES:
            address = _contact(booking, role, "email")
            if address is None or role not in tokens:
                continue                       # not claimed: adding the address later still sends
            kind = email_kind(role)
            if not await reminder_log.claim(booking_id, kind, now):
                continue                       # already told
            error = await _send_email(booking, role, address, f"{base_url}/ack/{tokens[role]}",
                                      driver_update=early and role == "passenger")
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


async def release_passenger(booking_id: int) -> None:
    """The passenger is to get the driver's details again (car plate added, or a resend).
    They already know the booking is confirmed, so the next one reads "Your driver is confirmed."
    (the EARLY mark, kept as 'skipped' so it counts as no message sent)."""
    for kind in (email_kind("passenger"), whatsapp_kind("passenger")):
        await db.execute("DELETE FROM booking_reminders WHERE booking_id = %s AND kind = %s",
                         (booking_id, kind))
    if await reminder_log.claim(booking_id, EARLY, datetime.now()):
        await reminder_log.record(booking_id, EARLY, reminder_log.STATE_SKIPPED, "details resent")


async def release_driver_email(booking_id: int) -> None:
    """The driver's email address changed: the confirmation sent (or failed) to the old
    address does not count, so the next save or check emails the new one. WhatsApp is kept,
    because the phone number did not change."""
    await db.execute("DELETE FROM booking_reminders WHERE booking_id = %s AND kind = %s",
                     (booking_id, email_kind("driver")))


async def whatsapp_passenger_due(now: datetime, base_url: str) -> list[dict]:
    """The 'received' and 'confirmed, driver to follow' WhatsApp messages still to send.

    A 'received' item drops off once the booking is no longer pending; a 'confirmed' item
    drops off once a driver is assigned (the driver-details message replaces it)."""
    items: list[dict] = []
    for which, (due, sent) in WA_KINDS.items():
        rows = await db.fetch_all(
            """
            SELECT b.*, b.id AS booking_id
            FROM bookings b
            JOIN booking_reminders d ON d.booking_id = b.id AND d.kind = %s
            LEFT JOIN booking_reminders s ON s.booking_id = b.id AND s.kind = %s
            WHERE s.booking_id IS NULL AND b.pickup_at >= %s
            ORDER BY b.pickup_at
            """,
            (due, sent, now),
        )
        for r in rows:
            b = dict(r)
            if which == "received" and b.get("status") != "pending":
                continue
            if which == "early" and (b.get("status") not in STATUSES
                                     or (b.get("driver_name") or "").strip()):
                continue
            if which == "received":
                text = whatsapp_received_text(b, track_link(base_url, b))
            else:
                tokens = await acks.ensure_tokens(int(b["booking_id"]))
                text = whatsapp_early_text(b, f"{base_url}/ack/{tokens.get('passenger', '')}")
            link = whatsapp.link_for(b.get("customer_phone") or "", text)
            items.append({"booking": b, "kind": which, "link": link,
                          "problem": None if link else "the passenger's phone number is not usable for WhatsApp"})
    return items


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
    """The check's pass: send any confirmation still owed. Returns how many were emailed.

    Only bookings with a driver: the 'confirmed, driver to follow' email goes from the Confirm
    press itself, so this pass never sweeps older confirmed bookings into sudden emails."""
    count = 0
    for booking in await candidates(now):
        count += len(await send(booking, base_url, now))
    return count
