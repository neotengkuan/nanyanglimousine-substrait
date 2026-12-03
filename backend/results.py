"""Results: what the AI booking system has changed, in numbers a nomination can quote.

Built 3 Dec 2026 for an SME AI Impact Awards nomination (IMDA and SBF). The judges ask for
measurable results, at least six months of real use, and how the team adopted it. This
module turns the booking app's own records into those numbers, month by month, so the
evidence collects itself from the first real booking.

Test bookings (`test_booking = 1`) and anything before the go-live date are left out.
Every figure is computed here from rows, never typed in. The one thing typed in is the
"before AI" baseline, because no system recorded how bookings were handled before.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import chat
import db
import state

LIVE_FROM_KEY = "results.live_from"
BASELINE_KEY = "results.baseline"

# Office hours for "received after hours": Monday to Friday, 9 am to 6 pm, Singapore time.
OFFICE_START, OFFICE_END = 9, 18

BASELINE_FIELDS = {
    "minutes_per_booking": "Minutes of staff time per booking, by phone or WhatsApp",
    "minutes_to_confirm": "Minutes from enquiry to confirmed booking",
    "after_hours_missed_per_month": "After-hours enquiries missed or answered next day, per month",
    "coordination_hours_per_week": "Hours a week chasing drivers and passengers before pickups",
    "late_or_missed_pickups_per_month": "Late or missed pickups per month",
}


# ------------------------------------------------------------------ pure calculations

def after_hours(received: datetime) -> bool:
    """Outside Monday–Friday 9 am–6 pm (Singapore time)."""
    return received.weekday() >= 5 or not (OFFICE_START <= received.hour < OFFICE_END)


def median_minutes(pairs: list[tuple[datetime | None, datetime | None]]) -> float | None:
    gaps = [(b - a).total_seconds() / 60 for a, b in pairs if a and b and b >= a]
    return round(statistics.median(gaps), 1) if gaps else None


def pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


@dataclass
class Period:
    label: str
    bookings: int = 0
    from_chat: int = 0
    after_hours: int = 0
    cancelled: int = 0
    completed: int = 0
    revenue_cents: int = 0
    minutes_to_confirm: float | None = None
    minutes_to_driver: float | None = None
    driver_ack_rate: float | None = None
    passenger_ack_rate: float | None = None
    driver_on_time_rate: float | None = None
    ratings: int = 0
    average_rating: float | None = None
    cases: int = 0
    red_cases: int = 0
    minutes_to_resolve: float | None = None
    messages_sent: int = 0
    extra: dict = field(default_factory=dict)


def summarise(label: str, bookings: list[dict], acks: list[dict], cases: list[dict],
              messages: int, clock_offset: timedelta) -> Period:
    """One period's figures from its rows. Pure: no database."""
    p = Period(label=label)
    live = [b for b in bookings if b["status"] != "cancelled"]
    p.bookings = len(live)
    p.cancelled = len(bookings) - len(live)
    p.from_chat = sum(1 for b in live if b.get("external_ref"))
    p.after_hours = sum(1 for b in live if after_hours(b["created_at"] + clock_offset))
    p.completed = sum(1 for b in live if b["status"] == "completed")
    p.revenue_cents = sum(int(b["quoted_total_cents"] or 0) for b in live
                          if b["status"] in ("confirmed", "in_progress", "completed"))
    # created_at is written by the database clock; every stamp the app writes is Singapore
    # time (chat.service_now), so created_at is shifted by the measured offset first.
    p.minutes_to_confirm = median_minutes(
        [(b["created_at"] + clock_offset, b.get("confirmed_at")) for b in live])
    p.minutes_to_driver = median_minutes(
        [(b["created_at"] + clock_offset, b.get("driver_assigned_at")) for b in live])

    by_booking = {b["id"]: b for b in live}
    done = {b["id"] for b in live if b["pickup_at"] <= chat.service_now()}
    for role in ("driver", "passenger"):
        rows = [a for a in acks if a["role"] == role and a["booking_id"] in done]
        acked = [a for a in rows if a.get("acknowledged_at")
                 and a["acknowledged_at"] <= by_booking[a["booking_id"]]["pickup_at"]]
        rate = pct(len(acked), len(rows))
        if role == "driver":
            p.driver_ack_rate = rate
            on_time = [a for a in rows if a.get("arrived_at")
                       and a["arrived_at"] <= by_booking[a["booking_id"]]["pickup_at"]]
            p.driver_on_time_rate = pct(len(on_time), len(rows))
        else:
            p.passenger_ack_rate = rate
    rated = [int(a["rating"]) for a in acks if a.get("rating") and a["booking_id"] in by_booking]
    p.ratings = len(rated)
    p.average_rating = round(statistics.mean(rated), 2) if rated else None

    p.cases = len(cases)
    p.red_cases = sum(1 for c in cases if c["light"] == "RED")
    p.minutes_to_resolve = median_minutes(
        [(c["created_at"] + clock_offset, c.get("resolved_at")) for c in cases])
    p.messages_sent = messages
    return p


def month_starts(first: date, last: date) -> list[date]:
    months, d = [], first.replace(day=1)
    while d <= last:
        months.append(d)
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return months


# ------------------------------------------------------------------ database

async def clock_offset() -> timedelta:
    """Database clock to Singapore time, rounded to the hour (0 when they agree)."""
    row = await db.fetch_one("SELECT NOW() AS now")
    if not row or not row.get("now"):
        return timedelta(0)
    hours = round((chat.service_now() - row["now"]).total_seconds() / 3600)
    return timedelta(hours=hours)


async def live_from() -> date | None:
    value = await state.get_value(LIVE_FROM_KEY)
    return date.fromisoformat(value) if value else None


async def set_live_from(value: date | None) -> None:
    await state.set_value(LIVE_FROM_KEY, value.isoformat() if value else "")


async def baseline() -> dict:
    raw = await state.get_value(BASELINE_KEY)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return {k: data.get(k) for k in BASELINE_FIELDS}


async def set_baseline(values: dict) -> dict:
    clean = {k: values.get(k) for k in BASELINE_FIELDS if values.get(k) not in (None, "")}
    await state.set_value(BASELINE_KEY, json.dumps(clean, separators=(",", ":"))[:500])
    return await baseline()


async def _rows(start: datetime, end: datetime):
    bookings = [dict(r) for r in await db.fetch_all(
        """
        SELECT id, reference, external_ref, status, created_at, pickup_at, confirmed_at,
               driver_assigned_at, completed_at, quoted_total_cents
        FROM bookings
        WHERE test_booking = 0 AND created_at >= %s AND created_at < %s
        """, (start, end))]
    ids = [b["id"] for b in bookings]
    acks: list[dict] = []
    if ids:
        marks = ",".join(["%s"] * len(ids))
        acks = [dict(r) for r in await db.fetch_all(
            f"""SELECT booking_id, role, acknowledged_at, arrived_at, rating
                FROM booking_acknowledgements WHERE booking_id IN ({marks})""", tuple(ids))]
    references = [b["reference"] for b in bookings]
    cases: list[dict] = []
    if references:
        marks = ",".join(["%s"] * len(references))
        cases = [dict(r) for r in await db.fetch_all(
            f"""SELECT light, created_at, resolved_at FROM cases
                WHERE booking_reference IN ({marks})""", tuple(references))]
    messages = 0
    if ids:
        marks = ",".join(["%s"] * len(ids))
        row = await db.fetch_one(
            f"""SELECT COUNT(*) AS n FROM booking_reminders
                WHERE state = 'sent' AND booking_id IN ({marks})""", tuple(ids))
        messages = int(row["n"]) if row else 0
    return bookings, acks, cases, messages


async def report(today: date | None = None) -> dict:
    today = today or chat.service_now().date()
    start = await live_from()
    offset = await clock_offset()
    first_row = await db.fetch_one(
        "SELECT MIN(created_at) AS first FROM bookings WHERE test_booking = 0")
    first = first_row["first"].date() if first_row and first_row.get("first") else None
    start = start or first
    months: list[Period] = []
    total = Period(label="Since go-live")
    if start:
        begin = datetime.combine(start, datetime.min.time())
        end = datetime.combine(today + timedelta(days=1), datetime.min.time())
        total = summarise("Since go-live", *await _rows(begin, end), offset)
        for m in month_starts(start, today):
            m_begin = max(datetime.combine(m, datetime.min.time()), begin)
            m_end = datetime.combine((m.replace(day=28) + timedelta(days=4)).replace(day=1),
                                     datetime.min.time())
            months.append(summarise(m.strftime("%b %Y"), *await _rows(m_begin, m_end), offset))
    days_live = (today - start).days + 1 if start else 0
    return {
        "live_from": start.isoformat() if start else None,
        "live_from_set": (await live_from()) is not None,
        "days_live": days_live,
        "six_months_on": (start + timedelta(days=183)).isoformat() if start else None,
        "total": total.__dict__,
        "months": [m.__dict__ for m in months],
        "baseline": await baseline(),
        "baseline_fields": BASELINE_FIELDS,
        "test_bookings": int((await db.fetch_one(
            "SELECT COUNT(*) AS n FROM bookings WHERE test_booking = 1"))["n"]),
    }
