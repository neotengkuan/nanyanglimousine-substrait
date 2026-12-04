"""The acknowledgement check: bookings that are about to need a person.

Two reminders, each with its own **grace period** before a case opens. Asking and
escalating are separate events, on purpose: a driver who is simply busy for ten minutes
should not put a RED case in front of staff.

  * acknowledgement — the request goes to the driver and the passenger at **T-60**, and a
    `missing-ack` case opens only if either is still missing at **T-45** (a 15-minute
    grace).
  * arrival — the driver's "have you arrived?" goes at **T-15**, and a `driver-arrival`
    case opens only if they have not pressed by **pickup** (a 15-minute grace).

Nothing is flagged inside either window: between T-60 and T-45 an unacknowledged trip is
still just a request, and between T-15 and pickup a driver who has not arrived is still on
their way. Both can be true of one booking, and should be: after pickup with nobody
acknowledged and nobody arrived, staff have two separate problems.

The reminders themselves are recorded in `booking_reminders` (V12) rather than on the
case, because a reminder now happens *before* its case exists. When the case does open it
inherits whatever the reminder's outcome was, so a mail failure is still visible to staff.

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
import reminder_log
import confirmations
import offers
import reminders

# When each request goes out.
ACK_REMINDER_AT = timedelta(minutes=60)     # T-60
ARRIVAL_REMINDER_AT = timedelta(minutes=15)  # T-15

# When each case may open. The gap between the two is the grace period.
ACK_GRACE = timedelta(minutes=15)           # case at T-45
ARRIVAL_GRACE = timedelta(minutes=0)        # case at pickup

# How far ahead the candidate query looks. It has to cover the *earliest* reminder (T-60)
# and the latest *case* (pickup), because the check drives both.
ACK_WINDOW = ACK_REMINDER_AT
# Kept for the arrival rule's own window; the case now opens at pickup, which is inside it.
ARRIVAL_WINDOW = ARRIVAL_REMINDER_AT

# The acknowledgement case and the reminder that precedes it are keyed separately on
# purpose: the reminder is claimed at T-60 (booking_reminders), the case is created at
# T-45 (cases.open_key). A resolved case must not resurrect, and a reminder that was
# already sent must not be sent again when the case opens.

RULE_MISSING_ACK = "missing-ack"
RULE_DRIVER_ARRIVAL = "driver-arrival"
# Since 2 Dec 2026 the passenger also presses "I've arrived" (T-15 request, case at pickup).
RULE_PASSENGER_ARRIVAL = "passenger-arrival"
# After the trip: the feedback request (1 to 5 stars) goes FEEDBACK_AFTER past pickup.
RULE_FEEDBACK = "feedback"
FEEDBACK_AFTER = timedelta(hours=2)
FEEDBACK_UNTIL = timedelta(hours=24)
# How far *back* the candidate query looks, so the arrival cases that open at pickup are
# still seen on the next 5-minute run. Before 2 Dec 2026 the window started at "now", so a
# booking whose pickup had just passed was never read again and its arrival case could not
# open (it needed a run at the exact minute of pickup).
LOOKBACK = timedelta(minutes=30)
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


def _stopped(booking: dict) -> bool:
    """The passenger asked not to proceed: the office is handling it (a RED case is already
    open), so no reminder or case is raised about this booking until staff act."""
    return booking.get("passenger_response") == "cancel"


def _without_unable_driver(booking: dict, fired: list[str]) -> list[str]:
    """A driver who said "unable" already has a RED case; chasing their acknowledgement or
    arrival as well adds noise. The passenger's own rules still apply."""
    if booking.get("driver_response") != "unable":
        return fired
    out = [r for r in fired if r != RULE_DRIVER_ARRIVAL]
    if RULE_MISSING_ACK in out and booking.get("passenger_acked_at") is not None:
        out.remove(RULE_MISSING_ACK)
    return out


def rules_for(booking: dict, now: datetime) -> list[str]:
    if _stopped(booking):
        return []
    return _without_unable_driver(booking, _rules_for(booking, now))


def _rules_for(booking: dict, now: datetime) -> list[str]:
    """Which **cases** a booking opens right now. Pure; testable to the minute.

    `booking` carries: pickup_at, driver_acked_at, passenger_acked_at, driver_arrived_at,
    driver_name, status. Times may be None; `pickup_at` must be a naive datetime.

    Deliberately says nothing about reminders: those are decided by `reminders_due`, and
    they happen earlier. A booking can be due a reminder and not yet due a case — that is
    the grace period, and it must not be flagged.
    """
    if booking.get("status") in _STATUSES_TO_SKIP:
        return []
    pickup_at = booking["pickup_at"]
    if pickup_at <= now:
        # At or after pickup the pre-pickup rules are moot, and the arrival case is what
        # applies: it opens *at* pickup, not a minute afterwards.
        return _rules_at_or_after_pickup(booking, now)
    if pickup_at >= now + ACK_REMINDER_AT:
        # Not close enough for anything yet.
        return []

    fired: list[str] = []
    # The acknowledgement case waits out its grace: only from T-45.
    if pickup_at - now <= ACK_REMINDER_AT - ACK_GRACE:
        if not (booking.get("driver_name") or "").strip():
            # Nothing else matters if nobody is driving: the reminder has no one to go to
            # and the trip cannot happen. On its own, not beside the acknowledgement rule,
            # because acknowledging a trip with no driver is not the problem to chase.
            fired.append(RULE_NO_DRIVER)
        elif booking.get("status") == "pending":
            # Assigned but never confirmed. Also on its own: an unconfirmed trip is the
            # thing to fix, and its acknowledgements are a consequence of that.
            fired.append(RULE_NOT_CONFIRMED)
        elif (booking.get("driver_acked_at") is None
              or booking.get("passenger_acked_at") is None):
            fired.append(RULE_MISSING_ACK)
    return fired


def _rules_at_or_after_pickup(booking: dict, now: datetime) -> list[str]:
    """The arrival cases, which open at pickup and not a minute before: one for the driver,
    one for the passenger, so staff can see which of them is missing."""
    fired = []
    if booking.get("driver_arrived_at") is None:
        fired.append(RULE_DRIVER_ARRIVAL)
    if booking.get("passenger_arrived_at") is None:
        fired.append(RULE_PASSENGER_ARRIVAL)
    return fired


def reminders_due(booking: dict, now: datetime) -> list[str]:
    """Which **reminders** are due right now, independent of when their case opens.

    Pure. The acknowledgement request goes at T-60 and the arrival request at T-15; the
    grace period is a property of the case, not of the request. Keeping the two decisions
    apart is what lets the request be sent early and the escalation wait.
    """
    if booking.get("status") in _STATUSES_TO_SKIP or _stopped(booking):
        return []
    pickup_at = booking["pickup_at"]
    if pickup_at < now:
        return []
    until = pickup_at - now

    due: list[str] = []
    # T-60: ask both roles whose acknowledgement is still missing.
    if until <= ACK_REMINDER_AT:
        if (booking.get("driver_acked_at") is None
                or booking.get("passenger_acked_at") is None):
            due.append(RULE_MISSING_ACK)
    # T-15: ask the driver and the passenger to press "I've arrived" when they are there.
    if until <= ARRIVAL_REMINDER_AT and (booking.get("driver_arrived_at") is None
                                         or booking.get("passenger_arrived_at") is None):
        due.append(RULE_DRIVER_ARRIVAL)
    return due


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
    if rule == RULE_PASSENGER_ARRIVAL:
        return (
            f"passenger has not confirmed arrival — {reference} picks up in {minutes} min"
        )
    driver_missing = booking.get("driver_acked_at") is None
    passenger_missing = booking.get("passenger_acked_at") is None
    # 3 Dec 2026: "no driver, passenger acknowledgement" read as "no driver" in the owner's
    # alert email. Say who has not acknowledged, in words.
    if driver_missing and passenger_missing:
        who = "neither the driver nor the passenger has acknowledged"
    elif driver_missing:
        who = "the driver has not acknowledged"
    else:
        who = "the passenger has not acknowledged"
    return f"{who} — {reference} picks up in {minutes} min"


def contacts(booking: dict) -> str | None:
    """Who to call about a booking case: the driver and the passenger, with phones."""
    parts = []
    if booking.get("driver_name") or booking.get("driver_phone"):
        parts.append("Driver " + " ".join(
            x for x in (booking.get("driver_name"), booking.get("driver_phone")) if x))
    if booking.get("customer_name") or booking.get("customer_phone"):
        parts.append("Passenger " + " ".join(
            x for x in (booking.get("customer_name"), booking.get("customer_phone")) if x))
    return "; ".join(parts)[:200] or None


async def candidates(now: datetime) -> list[dict]:
    """Non-cancelled, non-completed bookings picking up within the window.

    One query, because this runs on every page open: a per-booking read would turn a
    busy morning into hundreds of round trips.
    """
    start, end = now - LOOKBACK, now + ACK_WINDOW
    return await db.fetch_all(
        """
        SELECT b.id AS booking_id, b.reference, b.status, b.pickup_at,
               b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
               b.driver_email, b.customer_email, b.driver_phone, b.customer_phone, b.driver_plate,
               b.customer_name,
               b.reminder_ack_sent_at, b.reminder_arrival_sent_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.acknowledged_at END) AS driver_acked_at,
               MAX(CASE WHEN a.role = 'passenger' THEN a.acknowledged_at END) AS passenger_acked_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.arrived_at      END) AS driver_arrived_at,
               MAX(CASE WHEN a.role = 'passenger' THEN a.arrived_at      END) AS passenger_arrived_at,
               MAX(CASE WHEN a.role = 'driver'    THEN a.response        END) AS driver_response,
               MAX(CASE WHEN a.role = 'passenger' THEN a.response        END) AS passenger_response
        FROM bookings b
        LEFT JOIN booking_acknowledgements a ON a.booking_id = b.id
        WHERE b.status NOT IN ('cancelled', 'completed')
          AND b.pickup_at >= %s
          AND b.pickup_at < %s
        GROUP BY b.id, b.reference, b.status, b.pickup_at,
                 b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
                 b.driver_email, b.customer_email, b.driver_phone, b.customer_phone, b.driver_plate,
                 b.customer_name,
                 b.reminder_ack_sent_at, b.reminder_arrival_sent_at
        ORDER BY b.pickup_at
        """,
        (start, end),
    )


# One rule, one reminder kind. The rule names and the kinds differ on purpose:
# `driver-arrival` is what is wrong, `arrival` is what is sent.
RULE_REMINDER = {
    RULE_MISSING_ACK: reminders.KIND_ACK,
    RULE_DRIVER_ARRIVAL: reminders.KIND_ARRIVAL,
    RULE_FEEDBACK: reminders.KIND_FEEDBACK,
}


def feedback_due(booking: dict, now: datetime) -> bool:
    """Whether the after-trip feedback request is due. Pure. From pickup + 2 h for a day,
    for trips that were not cancelled, while someone has not rated yet."""
    if booking.get("status") == "cancelled":
        return False
    since = now - booking["pickup_at"]
    if not FEEDBACK_AFTER <= since <= FEEDBACK_UNTIL:
        return False
    return booking.get("driver_rated_at") is None or booking.get("passenger_rated_at") is None


async def feedback_candidates(now: datetime) -> list[dict]:
    """Trips that picked up between 24 h and 2 h ago: the feedback request's window."""
    return await db.fetch_all(
        """
        SELECT b.id AS booking_id, b.reference, b.status, b.pickup_at,
               b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
               b.driver_email, b.customer_email, b.driver_phone, b.customer_phone, b.driver_plate,
               MAX(CASE WHEN a.role = 'driver'    THEN a.rated_at END) AS driver_rated_at,
               MAX(CASE WHEN a.role = 'passenger' THEN a.rated_at END) AS passenger_rated_at
        FROM bookings b
        LEFT JOIN booking_acknowledgements a ON a.booking_id = b.id
        WHERE b.status <> 'cancelled'
          AND b.pickup_at >= %s
          AND b.pickup_at <= %s
        GROUP BY b.id, b.reference, b.status, b.pickup_at,
                 b.pickup_location, b.dropoff_location, b.vehicle_key, b.driver_name,
                 b.driver_email, b.customer_email, b.driver_phone, b.customer_phone, b.driver_plate
        ORDER BY b.pickup_at
        """,
        (now - FEEDBACK_UNTIL, now - FEEDBACK_AFTER),
    )

async def run(now: datetime | None = None, base_url: str | None = None) -> dict:
    """Run the check once. Returns {'created': n, 'reminded': n, 'ran_at': iso}.

    Two independent passes over the same candidate rows, because they answer different
    questions and happen at different times:

      * `reminders_due` — is it time to *ask* (T-60, T-15)?
      * `rules_for`     — is it time to *escalate* (T-45, pickup)?

    Dedupe of the case is the case table's unique `open_key`, so re-running — or two tabs
    polling, or a scheduler retry — adds nothing while the row exists. Dedupe of the
    reminder is the primary key of `booking_reminders`, claimed with an INSERT, so two
    overlapping runs send once between them.
    """
    moment = now or chat.service_now()
    rows = await candidates(moment)

    reminded = 0
    for booking in rows:
        for rule in reminders_due(booking, moment):
            if await _remind(booking, rule, moment, base_url):
                reminded += 1
    for booking in await feedback_candidates(moment):
        if feedback_due(booking, moment) and await _remind(booking, RULE_FEEDBACK, moment, base_url):
            reminded += 1
    # Booking confirmations still owed (Confirm pressed, driver assigned, someone not told).
    try:
        reminded += await confirmations.run(moment, base_url)
    except Exception:                          # noqa: BLE001 — never stop the escalations below
        log.warning("booking confirmation pass failed", exc_info=True)
    # Job offers (4 Dec 2026): the next batch where the gap has passed and nobody accepted.
    try:
        await offers.run(moment, base_url)
    except Exception:                          # noqa: BLE001
        log.warning("driver offer pass failed", exc_info=True)

    created = 0
    for booking in rows:
        for rule in rules_for(booking, moment):
            case_id = await cases.create_case(
                origin="check",
                message=reason_for(rule, booking, moment),
                light="RED",
                reason=f"staff now: {reason_for(rule, booking, moment)}",
                contact=contacts(booking),
                booking_reference=booking.get("reference"),
                booking_status=booking.get("status"),
                open_key=f"check:{booking['booking_id']}:{rule}",
            )
            if case_id is None:
                continue
            created += 1
            case = await cases.get_case(case_id)
            # A reminder sent before this case existed still has to show its outcome, so
            # the case inherits any recorded failure rather than starting blank.
            inherited = await reminder_log.latest_error(int(booking["booking_id"]))
            if inherited is not None:
                await cases.set_reminder(case_id, inherited[0], inherited[1])
            await notify.notify_red(case)

    return {
        "created": created,
        "reminded": reminded,
        "ran_at": moment.strftime("%Y-%m-%dT%H:%M:%S"),
    }


async def _remind(booking: dict, rule: str, moment: datetime,
                  base_url: str | None) -> bool:
    """Send the rule's reminder once, if anyone still needs it.

    The claim is made before sending and survives a failed send: a broken mailer does not
    heal in five minutes, and retrying it every run is the duplicate blast the once-only
    rule exists to prevent. The failure is recorded instead, and travels onto the case when
    it opens.
    """
    kind = RULE_REMINDER[rule]
    wanted = reminders.recipients_wanted(booking, kind)
    if not wanted:
        # Everyone this reminder concerns has already done their bit.
        return False
    if not any((address or "").strip() for _role, address in wanted):
        # Nobody has an address on file, so there is nothing to send. No claim either:
        # adding the address later must still get the reminder.
        return False
    if not base_url:
        # No way to build a usable link. No claim, so it can still go later.
        await reminder_log.record(int(booking["booking_id"]), kind,
                                  reminder_log.STATE_FAILED,
                                  "no base URL to build the link")
        return False

    booking_id = int(booking["booking_id"])
    if not await reminder_log.claim(booking_id, kind, moment):
        # Another run got there first. Not an error — the normal outcome of a retry.
        return False

    outcome = await reminders.send(booking, kind, base_url)
    if outcome.failed:
        await reminder_log.record(booking_id, kind, reminder_log.STATE_FAILED, outcome.error)
    elif outcome.skipped:
        await reminder_log.record(
            booking_id, kind, reminder_log.STATE_SENT,
            "not mailed (no address): " + ", ".join(outcome.skipped),
        )
    else:
        await reminder_log.record(booking_id, kind, reminder_log.STATE_SENT, None)
    return bool(outcome.attempted)
