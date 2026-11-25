"""The acknowledgement check: bookings that are about to need a person.

Two independent rules, both evaluated **before pickup only**:

  * `missing-ack`   — pickup is in the next 60 minutes and the driver's or the
    passenger's acknowledgement is missing. One case per booking, whatever is missing.
  * `driver-arrival` — pickup is in the next 15 minutes and the driver has not confirmed
    "arrived at the pickup point". A separate rule about a separate fact (V6, N14): a
    driver can have accepted the trip and still not be at the kerb.

Both can fire for one booking, and should: at T-20 the booking is missing acknowledgements
*and* missing arrival, which are two different problems for staff to chase.

Nothing here calls Jev. The light is RED by construction and the reason names the rule, so
the "triage unavailable" fallback cannot apply.

Substrait has no scheduler (no cron in the manifest, one container), so this runs when the
queue page opens, every 5 minutes while it stays open, and when staff press the button.
That limitation is stated on the page and in the README rather than papered over.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import cases
import chat
import db
import notify

# The windows, as constants so the boundary tests and the page copy agree.
ACK_WINDOW = timedelta(minutes=60)
ARRIVAL_WINDOW = timedelta(minutes=15)

RULE_MISSING_ACK = "missing-ack"
RULE_DRIVER_ARRIVAL = "driver-arrival"

_STATUSES_TO_SKIP = ("cancelled", "completed")


def window(now: datetime | None = None) -> tuple[datetime, datetime]:
    """The [now, now + 60 min) span both rules draw from."""
    moment = now or chat.service_now()
    return moment, moment + ACK_WINDOW


def rules_for(booking: dict, now: datetime) -> list[str]:
    """Which rules a booking trips. Pure, so the boundaries are testable to the minute.

    `booking` carries: pickup_at, driver_acked_at, passenger_acked_at, driver_arrived_at,
    status. Times may be None; `pickup_at` must be a naive datetime.
    """
    if booking.get("status") in _STATUSES_TO_SKIP:
        return []
    pickup_at = booking["pickup_at"]
    if pickup_at < now or pickup_at >= now + ACK_WINDOW:
        # Not ahead of us, or not close enough: neither rule applies.
        return []

    fired: list[str] = []
    if booking.get("driver_acked_at") is None or booking.get("passenger_acked_at") is None:
        fired.append(RULE_MISSING_ACK)
    if pickup_at < now + ARRIVAL_WINDOW and booking.get("driver_arrived_at") is None:
        fired.append(RULE_DRIVER_ARRIVAL)
    return fired


def reason_for(rule: str, booking: dict, now: datetime) -> str:
    minutes = max(0, int((booking["pickup_at"] - now).total_seconds() // 60))
    reference = booking.get("reference") or str(booking.get("booking_id", ""))
    if rule == RULE_DRIVER_ARRIVAL:
        return (
            f"driver has not confirmed arrival — {reference} picks up in {minutes} min"
        )
    missing = []
    if booking.get("driver_acked_at") is None:
        missing.append("driver")
    if booking.get("passenger_acked_at") is None:
        missing.append("passenger")
    return (
        f"no {', '.join(missing)} acknowledgement — {reference} picks up in {minutes} min"
    )


async def candidates(now: datetime) -> list[dict]:
    """Non-cancelled, non-completed bookings picking up within the window.

    One query, because this runs on every page open: a per-booking read would turn a
    busy morning into hundreds of round trips.
    """
    start, end = now, now + ACK_WINDOW
    return await db.fetch_all(
        """
        SELECT b.id AS booking_id, b.reference, b.status, b.pickup_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.acknowledged_at END) AS driver_acked_at,
               MAX(CASE WHEN a.role = 'passenger' THEN a.acknowledged_at END) AS passenger_acked_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.arrived_at      END) AS driver_arrived_at
        FROM bookings b
        LEFT JOIN booking_acknowledgements a ON a.booking_id = b.id
        WHERE b.status NOT IN ('cancelled', 'completed')
          AND b.pickup_at >= %s
          AND b.pickup_at < %s
        GROUP BY b.id, b.reference, b.status, b.pickup_at
        ORDER BY b.pickup_at
        """,
        (start, end),
    )


async def run(now: datetime | None = None) -> dict:
    """Run both rules once. Returns {'created': n, 'ran_at': iso}.

    Dedupe is the case table's job: each rule's case carries
    `check:<booking_id>:<rule>` as its `open_key`, so re-running — or two tabs both
    polling — adds nothing while the row exists, open or resolved.
    """
    moment = now or chat.service_now()
    rows = await candidates(moment)

    created = 0
    for booking in rows:
        for rule in rules_for(booking, moment):
            case_id = await cases.create_case(
                origin="check",
                message=reason_for(rule, booking, moment),
                light="RED",
                reason=f"staff now: {reason_for(rule, booking, moment)}",
                booking_reference=booking.get("reference"),
                open_key=f"check:{booking['booking_id']}:{rule}",
            )
            if case_id is not None:
                created += 1
                await notify.notify_red(await cases.get_case(case_id))
    return {"created": created, "ran_at": moment.strftime("%Y-%m-%dT%H:%M:%S")}