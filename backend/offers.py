"""Batch job offers: offer a booking to drivers in batches until one accepts.

Added 4 Dec 2026, the AWS counterpart of Power Automate's "Create Batch Driver Offers" and
"Process Driver WhatsApp Link Response" (which send to 5 drivers, wait 2 minutes, then send
to the rest). Here: batch_size() drivers per batch by priority rank, gap() between batches,
at most max_batches() batches (settings OFFER_BATCH_SIZE, OFFER_GAP_MINUTES,
OFFER_MAX_BATCHES). Only drivers whose own answers fit the booking are offered it
(drivers.fits). The first driver to accept is assigned, in one conditional UPDATE, so two
drivers pressing Accept at the same moment cannot both win; every other open offer for the
booking is withdrawn and shows "job already taken". From then on the booking goes through
the established workflow: confirmation to both, T-60 and T-15 reminders, arrival, feedback.

Each offer is emailed to the driver (when they have an email) and listed on the Cases page
for WhatsApp, like the reminders.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

import cases
import db
import drivers
import notify

log = logging.getLogger(__name__)

# Settings, read on every use so `set_one.sh OFFER_BATCH_SIZE` takes effect at once. Same
# rhythm as Power Automate to start: 5 drivers, then the next 5 two minutes later, up to 10
# batches. With 500 drivers, OFFER_BATCH_SIZE=50 gives 10 batches of 50.
def _setting(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(int(os.getenv(name) or default), high))
    except ValueError:
        return default


def batch_size() -> int:
    return _setting("OFFER_BATCH_SIZE", 5, 1, 200)


def gap() -> timedelta:
    return timedelta(minutes=_setting("OFFER_GAP_MINUTES", 2, 1, 60))


def max_batches() -> int:
    return _setting("OFFER_MAX_BATCHES", 10, 1, 50)


OPEN_STATUSES = ("pending", "confirmed")


def offer_lines(booking: dict) -> list[str]:
    """The trip as a driver sees it in an offer: no customer price. Pure."""
    when = booking["pickup_at"]
    when = when.strftime("%a %d %b %Y, %H:%M") if isinstance(when, datetime) else str(when)[:16]
    lines = [
        f"Booking:  {booking.get('reference') or ''}",
        f"Pickup:   {when} (Singapore time)",
        f"From:     {booking.get('pickup_location') or '—'}",
        f"To:       {booking.get('dropoff_location') or '—'}",
    ]
    if booking.get("flight_number"):
        lines.append(f"Flight:   {booking['flight_number']}")
    lines.append(f"Passengers: {booking.get('passengers') or '—'}; bags: "
                 f"{booking.get('large_luggage') or 0} large, {booking.get('small_luggage') or 0} small")
    extras = []
    if booking.get("meet_and_greet"):
        extras.append("Meet & Greet with placard")
    if booking.get("infant_seat") or booking.get("booster_seat"):
        extras.append("young children on board")
    if booking.get("driver_gender_pref") in ("female", "male"):
        extras.append("lady driver requested" if booking["driver_gender_pref"] == "female" else "male driver requested")
    if booking.get("non_smoking_driver"):
        extras.append("non-smoking driver requested")
    about = []
    if booking.get("passenger_gender") in ("female", "male"):
        about.append(booking["passenger_gender"])
    if booking.get("passenger_smoker") is not None:
        about.append("smoker" if booking["passenger_smoker"] else "non-smoker")
    if extras:
        lines.append("Needs:    " + ", ".join(extras))
    if about:
        lines.append("Passenger: " + ", ".join(about))
    return lines


def email_body(booking: dict, driver: dict, accept_link: str, profile_link: str) -> str:
    return "\n".join([
        f"Hello {driver.get('name') or ''},", "",
        "A new job is available. The first driver to accept gets it.", "",
        *offer_lines(booking), "",
        f"Accept or decline here:\n{accept_link}", "",
        f"Your driver profile (food, luggage, Meet & Greet, children):\n{profile_link}", "",
        "— Nanyang Limousine", "",
    ])


def whatsapp_text(booking: dict, accept_link: str) -> str:
    when = booking["pickup_at"]
    when = when.strftime("%a %d %b, %H:%M") if isinstance(when, datetime) else str(when)[:16]
    return "\n".join([
        f"Nanyang Limousine — job offer {booking.get('reference') or ''}",
        f"Pickup {when} at {booking.get('pickup_location') or '—'}",
        f"To {booking.get('dropoff_location') or '—'}",
        "First to accept gets the job:",
        accept_link,
    ])


async def _email(booking: dict, driver: dict, base_url: str, token: str) -> tuple[str, str | None]:
    if not driver.get("email"):
        return "no_email", None
    configured = notify.config()
    if configured is None:
        return "failed", "email is not configured"
    sender, password, _owner = configured
    m = EmailMessage()
    m["From"] = sender
    m["To"] = driver["email"]
    m["Subject"] = f"Job offer {booking.get('reference') or ''}"
    m.set_content(email_body(booking, driver, f"{base_url}/offer/{token}",
                             f"{base_url}/driver/{driver['profile_token']}"))
    try:
        await run_in_threadpool(notify._send, sender, password, m)
    except Exception as exc:          # noqa: BLE001
        return "failed", notify._redact(f"{type(exc).__name__}: {exc}", password)[:300]
    return "sent", None


async def _booking(booking_id: int) -> dict | None:
    r = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking_id,))
    return dict(r) if r else None


async def offered(booking_id: int) -> list[dict]:
    rows = await db.fetch_all(
        """SELECT o.*, d.name AS driver_name, d.phone AS driver_phone, d.email AS driver_email
           FROM driver_offers o JOIN drivers d ON d.id = o.driver_id
           WHERE o.booking_id = %s ORDER BY o.batch_no, o.id""", (booking_id,))
    return [dict(r) for r in rows]


async def send_batch(booking: dict, batch_no: int, now: datetime, base_url: str) -> int:
    """Offer the booking to the next BATCH_SIZE eligible drivers not yet offered it."""
    already = {int(o["driver_id"]) for o in await offered(int(booking["id"]))}
    pool = [d for d in drivers.order(await drivers.list_all(active_only=True), booking)
            if int(d["id"]) not in already][:batch_size()]
    for d in pool:
        token = drivers.new_token()
        await db.execute(
            """INSERT INTO driver_offers (booking_id, driver_id, batch_no, token, sent_at)
               VALUES (%s, %s, %s, %s, %s)""", (booking["id"], d["id"], batch_no, token, now))
        state, error = await _email(booking, d, base_url, token)
        await db.execute("UPDATE driver_offers SET email_state = %s, email_error = %s WHERE token = %s",
                         (state, error, token))
    return len(pool)


async def start(booking_id: int, now: datetime, base_url: str) -> dict:
    """Begin offering a booking. Raises ValueError when it cannot be offered."""
    b = await _booking(booking_id)
    if b is None:
        raise ValueError("No such booking.")
    if b["status"] not in OPEN_STATUSES:
        raise ValueError("Only a pending or confirmed booking can be offered to drivers.")
    if (b.get("driver_name") or "").strip():
        raise ValueError("This booking already has a driver.")
    if b.get("offers_started_at") and not b.get("offers_stopped_at"):
        raise ValueError("Offers for this booking are already going out.")
    await db.execute("UPDATE bookings SET offers_started_at = %s, offers_stopped_at = NULL WHERE id = %s",
                     (now, booking_id))
    last = await db.fetch_one("SELECT COALESCE(MAX(batch_no), 0) AS n FROM driver_offers WHERE booking_id = %s",
                              (booking_id,))
    sent = await send_batch(b, int(last["n"]) + 1, now, base_url)
    if sent == 0:
        await stop(booking_id, now)
        await _no_driver_case(b, "no driver in the register fits this booking")
        raise ValueError("No active driver in the register fits this booking (check preferences).")
    return await status(booking_id)


async def stop(booking_id: int, now: datetime) -> None:
    await db.execute("UPDATE bookings SET offers_stopped_at = %s WHERE id = %s AND offers_stopped_at IS NULL",
                     (now, booking_id))
    await db.execute("UPDATE driver_offers SET response = 'withdrawn', responded_at = %s "
                     "WHERE booking_id = %s AND response = 'pending'", (now, booking_id))


async def _no_driver_case(b: dict, why: str) -> None:
    case_id = await cases.create_case(
        origin="check", light="RED",
        message=f"no driver accepted the job offer — {b.get('reference')}: {why}",
        reason=f"staff now: no driver accepted — {why}",
        booking_reference=b.get("reference"), booking_status=b.get("status"),
        open_key=f"offers:{b['id']}:none",
    )
    if case_id is not None:
        await notify.notify_red(await cases.get_case(case_id))


async def run(now: datetime, base_url: str | None) -> int:
    """The scheduler's pass: next batch where the gap has passed and nobody accepted."""
    if not base_url:
        return 0
    rows = await db.fetch_all(
        """SELECT b.*, MAX(o.batch_no) AS last_batch, MAX(o.sent_at) AS last_sent
           FROM bookings b JOIN driver_offers o ON o.booking_id = b.id
           WHERE b.offers_started_at IS NOT NULL AND b.offers_stopped_at IS NULL
           GROUP BY b.id""")
    sent = 0
    for r in rows:
        b = dict(r)
        if b["status"] not in OPEN_STATUSES or (b.get("driver_name") or "").strip() \
                or b["pickup_at"] <= now:
            await stop(int(b["id"]), now)       # assigned by hand, cancelled, or too late
            continue
        if now - b["last_sent"] < gap():
            continue
        if int(b["last_batch"]) >= max_batches():
            await stop(int(b["id"]), now)
            await _no_driver_case(b, f"{max_batches()} batches sent")
            continue
        n = await send_batch(b, int(b["last_batch"]) + 1, now, base_url)
        if n == 0:
            await stop(int(b["id"]), now)
            await _no_driver_case(b, "every fitting driver has been offered it")
        sent += n
    return sent


async def by_token(token: str) -> dict | None:
    r = await db.fetch_one(
        """SELECT o.*, d.name AS driver_name, d.phone AS driver_phone, d.email AS driver_email,
                  d.car_plate AS driver_plate, d.profile_token
           FROM driver_offers o JOIN drivers d ON d.id = o.driver_id WHERE o.token = %s""", (token,))
    return dict(r) if r else None


async def accept(token: str, now: datetime) -> tuple[str, int | None]:
    """('accepted' | 'taken' | 'closed' | 'declined' | 'unknown', booking id when accepted).

    The booking UPDATE only succeeds while it has no driver, so exactly one acceptance wins.
    """
    o = await by_token(token)
    if o is None:
        return "unknown", None
    if o["response"] == "accepted":
        return "accepted", int(o["booking_id"])
    if o["response"] == "declined":
        return "declined", None
    if o["response"] == "withdrawn":
        return "taken", None
    won = await db.execute(
        """UPDATE bookings SET driver_name = %s, driver_phone = %s, driver_email = %s,
                  driver_plate = %s, driver_id = %s,
                  status = CASE WHEN status = 'pending' THEN 'confirmed' ELSE status END
           WHERE id = %s AND (driver_name IS NULL OR driver_name = '')
             AND status IN ('pending', 'confirmed')""",
        (o["driver_name"], o["driver_phone"], o["driver_email"], o["driver_plate"],
         o["driver_id"], o["booking_id"]))
    if not won:
        await db.execute("UPDATE driver_offers SET response = 'withdrawn', responded_at = %s WHERE id = %s",
                         (now, o["id"]))
        return "taken", None
    await db.execute("UPDATE driver_offers SET response = 'accepted', responded_at = %s WHERE id = %s",
                     (now, o["id"]))
    await stop(int(o["booking_id"]), now)
    return "accepted", int(o["booking_id"])


async def decline(token: str, now: datetime) -> str:
    o = await by_token(token)
    if o is None:
        return "unknown"
    if o["response"] != "pending":
        return o["response"]
    await db.execute("UPDATE driver_offers SET response = 'declined', responded_at = %s WHERE id = %s",
                     (now, o["id"]))
    return "declined"


async def status(booking_id: int) -> dict:
    b = await _booking(booking_id) or {}
    rows = await offered(booking_id)
    return {
        "booking_id": booking_id,
        "active": bool(b.get("offers_started_at")) and not b.get("offers_stopped_at"),
        "started_at": str(b.get("offers_started_at") or "") or None,
        "batches": max([int(r["batch_no"]) for r in rows], default=0),
        "offers": [{"driver": r["driver_name"], "batch": int(r["batch_no"]), "response": r["response"],
                    "email": r["email_state"], "whatsapp_at": str(r["whatsapp_at"] or "") or None}
                   for r in rows],
    }


async def whatsapp_due() -> list[dict]:
    """Open offers not yet opened on WhatsApp by staff, for the Cases page list."""
    rows = await db.fetch_all(
        """SELECT o.id, o.token, o.booking_id, d.name AS driver_name, d.phone AS driver_phone,
                  b.reference, b.pickup_at, b.pickup_location, b.dropoff_location
           FROM driver_offers o JOIN drivers d ON d.id = o.driver_id JOIN bookings b ON b.id = o.booking_id
           WHERE o.response = 'pending' AND o.whatsapp_at IS NULL
           ORDER BY b.pickup_at, o.batch_no, o.id""")
    return [dict(r) for r in rows]


async def mark_whatsapp(offer_id: int, now: datetime) -> None:
    await db.execute("UPDATE driver_offers SET whatsapp_at = %s WHERE id = %s AND whatsapp_at IS NULL",
                     (now, offer_id))
