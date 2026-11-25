"""The acknowledgement check: bookings that are about to need a person.

Two independent rules, both evaluated **before pickup only**, and a reminder for each
rule's people (see `reminders`):

  * `missing-ack`   — pickup is in the next 60 minutes and the driver's or the
    passenger's acknowledgement is missing. One case per booking, whatever is missing.
  * `driver-arrival` — pickup is in the next 15 minutes and the driver has not confirmed
    "arrived at the pickup point". A separate rule about a separate fact (V6, N14): a
    driver can have accepted the trip and still not be at the kerb.

Each rule also emails the people still missing their action: the acknowledgement reminder
at T-60 (driver and passenger, each their own link), the arrival reminder at T-15 (driver).
The booking carries a stamp per kind so the same reminder is never sent twice; the case
carries the outcome so a failed send is visible to staff.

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

import logging

import cases
import chat
import db
import notify
import reminders

# The windows, as constants so the boundary tests and the page copy agree.
ACK_WINDOW = timedelta(minutes=60)
ARRIVAL_WINDOW = timedelta(minutes=15)

RULE_MISSING_ACK = "missing-ack"
RULE_DRIVER_ARRIVAL = "driver-arrival"
# At T-60, the two things that make every later rule moot: nobody to drive, and a trip the
# office never confirmed. Both are checked from the same candidates as the acknowledgement
# rule, so they cost no extra query.
RULE_NO_DRIVER = "no-driver"
RULE_NOT_CONFIRMED = "not-confirmed"

log = logging.getLogger(__name__)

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
    if not (booking.get("driver_name") or "").strip():
        # Nothing else matters if nobody is driving: the reminder has no one to go to and
        # the trip cannot happen. Raised on its own, not alongside the acknowledgement
        # rule, because acknowledging a trip with no driver is not the problem to chase.
        fired.append(RULE_NO_DRIVER)
    elif booking.get("status") == "pending":
        # Assigned but never confirmed. Also on its own: an unconfirmed trip is the thing
        # to fix, and its acknowledgements are a consequence of that, not a second job.
        fired.append(RULE_NOT_CONFIRMED)
    elif booking.get("driver_acked_at") is None or booking.get("passenger_acked_at") is None:
        fired.append(RULE_MISSING_ACK)
    if pickup_at < now + ARRIVAL_WINDOW and booking.get("driver_arrived_at") is None:
        fired.append(RULE_DRIVER_ARRIVAL)
    return fired


def reason_for(rule: str, booking: dict, now: datetime) -> str:
    minutes = max(0, int((booking["pickup_at"] - now).total_seconds() // 60))
    reference = booking.get("reference") or str(booking.get("booking_id", ""))
    if rule == RULE_NO_DRIVER:
        return f"no driver assigned — {reference} picks up in {minutes} min"
    if rule == RULE_NOT_CONFIRMED:
        return f"booking not confirmed — {reference} picks up in {minutes} min"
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
               b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
               b.driver_email, b.customer_email,
               b.reminder_ack_sent_at, b.reminder_arrival_sent_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.acknowledged_at END) AS driver_acked_at,
               MAX(CASE WHEN a.role = 'passenger' THEN a.acknowledged_at END) AS passenger_acked_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.arrived_at      END) AS driver_arrived_at
        FROM bookings b
        LEFT JOIN booking_acknowledgements a ON a.booking_id = b.id
        WHERE b.status NOT IN ('cancelled', 'completed')
          AND b.pickup_at >= %s
          AND b.pickup_at < %s
        GROUP BY b.id, b.reference, b.status, b.pickup_at,
                 b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
                 b.driver_email, b.customer_email,
                 b.reminder_ack_sent_at, b.reminder_arrival_sent_at
        ORDER BY b.pickup_at
        """,
        (start, end),
    )


# One rule, one reminder, one stamp. The rule names and the reminder kinds differ on
# purpose: `driver-arrival` is what is wrong, `arrival` is what is sent.
RULE_REMINDER = {
    RULE_MISSING_ACK: (reminders.KIND_ACK, "reminder_ack_sent_at"),
    RULE_DRIVER_ARRIVAL: (reminders.KIND_ARRIVAL, "reminder_arrival_sent_at"),
}

# Rules that raise a case for staff but never email anybody. "No driver" has nobody to
# write to (that is the whole problem), and a pending booking is the office's own business
# — the customer asking them to confirm it is the wrong direction.
NO_REMINDER_RULES = (RULE_NO_DRIVER, RULE_NOT_CONFIRMED)

# Claiming a reminder is a conditional UPDATE, not a read-then-write: two runs that
# overlap (an EventBridge retry landing on the same minute as a manual "Run check now")
# both read "not stamped" and both send if the check and the write are separate. The
# `WHERE ... IS NULL` makes the row itself the lock — MySQL reports how many rows it
# changed, and only the caller that changed one may send.
STAMP_SQL = {
    "reminder_ack_sent_at": (
        "UPDATE bookings SET reminder_ack_sent_at = %s "
        "WHERE id = %s AND reminder_ack_sent_at IS NULL"
    ),
    "reminder_arrival_sent_at": (
        "UPDATE bookings SET reminder_arrival_sent_at = %s "
        "WHERE id = %s AND reminder_arrival_sent_at IS NULL"
    ),
}


async def _claim_reminder(booking_id: int, column: str, at: datetime) -> bool:
    """Take the right to send this reminder. True for exactly one caller.

    Returns False when another run has already claimed it — which is the normal outcome of
    a retry, not an error.
    """
    affected = await db.execute(STAMP_SQL[column], (at, booking_id))
    return affected == 1


async def _remind(booking: dict, rule: str, case_id: int | None, moment: datetime,
                  base_url: str | None, stamp_column: str) -> bool:
    """Send the rule's reminder once. Returns True when an email was actually attempted.

    The stamp is written **before** sending, and written even when the send fails: a
    stamp is what stops the next five-minute check from trying again, and a broken Gmail
    login does not heal in five minutes. The failure goes on the case instead.
    """
    kind = RULE_REMINDER[rule][0]
    if booking.get(stamp_column) is not None:
        return False
    wanted = reminders.recipients_wanted(booking, kind)
    if not wanted:
        # Everyone this reminder concerns has already done their bit.
        return False
    if not any((address or "").strip() for _role, address in wanted):
        # Nobody has an address on file, so there is nothing to send. Leave the stamp
        # alone: adding the address later must still get the reminder.
        return False
    if not base_url:
        # No way to build a usable link; saying so on the case is better than mailing one
        # that goes nowhere, and the stamp stays clear so it can be sent later.
        if case_id is not None:
            await _record_reminder(case_id, "failed", "no base URL to build the link")
        return False

    claimed = await _claim_reminder(int(booking["booking_id"]), stamp_column, moment)
    if not claimed:
        # Another run got there first between our read and this write. Sending now would
        # be the duplicate the stamp exists to prevent.
        return False
    outcome = await reminders.send(booking, kind, base_url)

    if case_id is not None and outcome.attempted:
        if outcome.failed:
            await _record_reminder(case_id, "failed", outcome.error)
        elif outcome.skipped:
            await _record_reminder(
                case_id, "sent",
                "not mailed (no address): " + ", ".join(outcome.skipped),
            )
        else:
            await _record_reminder(case_id, "sent", None)
    return bool(outcome.attempted)


async def _record_reminder(case_id: int, state: str, error: str | None) -> None:
    try:
        await cases.set_reminder(case_id, state, error)
    except Exception:          # noqa: BLE001 — recording must never break the check
        log.warning("could not record reminder state for case %s", case_id, exc_info=True)


async def run(now: datetime | None = None, base_url: str | None = None) -> dict:
    """Run both rules once. Returns {'created': n, 'reminded': n, 'ran_at': iso}.

    Dedupe of the *case* is the case table's job: each rule's case carries
    `check:<booking_id>:<rule>` as its `open_key`, so re-running — or two tabs both
    polling — adds nothing while the row exists, open or resolved.

    Dedupe of the *reminder* is the booking's stamp, which is separate on purpose: a
    resolved case must not resurrect, but a reminder that could not be sent (no address
    yet) should still go out once one is added.
    """
    moment = now or chat.service_now()
    rows = await candidates(moment)

    created = 0
    reminded = 0
    for booking in rows:
        for rule in rules_for(booking, moment):
            case_id = await cases.create_case(
                origin="check",
                message=reason_for(rule, booking, moment),
                light="RED",
                reason=f"staff now: {reason_for(rule, booking, moment)}",
                booking_reference=booking.get("reference"),
                booking_status=booking.get("status"),
                open_key=f"check:{booking['booking_id']}:{rule}",
            )
            if case_id is not None:
                created += 1
                await notify.notify_red(await cases.get_case(case_id))

            # The case may already exist from an earlier run; its id is what the reminder
            # outcome is recorded on either way.
            target = case_id
            if target is None:
                existing = await cases.get_case_by_open_key(
                    f"check:{booking['booking_id']}:{rule}"
                )
                target = existing["id"] if existing else None

            if rule in NO_REMINDER_RULES:
                continue
            if await _remind(booking, rule, target, moment, base_url,
                             RULE_REMINDER[rule][1]):
                reminded += 1
    return {
        "created": created,
        "reminded": reminded,
        "ran_at": moment.strftime("%Y-%m-%dT%H:%M:%S"),
    }