"""The acknowledgement check, to the minute.

`rules_for` is pure, so every boundary here is exact. `run` is exercised with a stubbed
query, which also count-checks the round trips: this runs on every queue page open.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import checks  # noqa: E402

NOW = datetime(2026, 11, 25, 18, 0)


def booking(minutes_from_now=30, driver_acked=False, passenger_acked=False,
            driver_arrived=False, status="confirmed", booking_id=7, reference="NL-ABC123",
            driver_name="Ravi Kumar", passenger_arrived=None):
    # Since 2 Dec 2026 the passenger also presses "I've arrived". Unless a test says
    # otherwise the passenger does what the driver did, so the older tests keep meaning
    # "everyone arrived" or "nobody arrived".
    if passenger_arrived is None:
        passenger_arrived = driver_arrived
    return {
        "booking_id": booking_id,
        "reference": reference,
        "status": status,
        "pickup_at": NOW + timedelta(minutes=minutes_from_now),
        "driver_acked_at": NOW if driver_acked else None,
        "passenger_acked_at": NOW if passenger_acked else None,
        "driver_arrived_at": NOW if driver_arrived else None,
        "passenger_arrived_at": NOW if passenger_arrived else None,
        # Columns the real candidate query returns; reminders read them.
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "vehicle_key": "toyota_alphard_vellfire", "driver_name": driver_name,
        "driver_email": None, "customer_email": None,
        "reminder_ack_sent_at": None, "reminder_arrival_sent_at": None,
    }


# ------------------------------------------------------------------- windows

# The window boundaries these used to cover are now the grace tests at the bottom of the
# file: they changed on purpose (request at T-60, case at T-45; arrival case at pickup).


def test_either_acknowledgement_missing_is_one_case_not_two():
    for kwargs in ({"driver_acked": False, "passenger_acked": False},
                   {"driver_acked": True, "passenger_acked": False},
                   {"driver_acked": False, "passenger_acked": True}):
        fired = checks.rules_for(booking(driver_arrived=True, **kwargs), NOW)
        assert fired == ["missing-ack"], kwargs


def test_both_acknowledged_within_60_minutes_is_no_case():
    fired = checks.rules_for(booking(driver_acked=True, passenger_acked=True,
                                     driver_arrived=True), NOW)
    assert fired == []


def test_acknowledging_the_trip_does_not_confirm_arrival():
    """The D2 ruling: acknowledgement and arrival are different facts. Inside the arrival
    window (T-10) the driver is asked, and at pickup the case still opens for a fully
    acknowledged trip that never confirmed arrival."""
    b = booking(minutes_from_now=10, driver_acked=True, passenger_acked=True,
                driver_arrived=False)
    assert checks.rules_for(b, NOW) == [], "still inside the grace: no case yet"
    assert "driver-arrival" in checks.reminders_due(b, NOW), "but the ask has gone"
    at_pickup = booking(minutes_from_now=0, driver_acked=True, passenger_acked=True,
                        driver_arrived=False)
    assert checks.rules_for(at_pickup, NOW) == ["driver-arrival", "passenger-arrival"]


def test_arrival_within_15_minutes_clears_the_arrival_rule():
    b = booking(driver_acked=True, passenger_acked=True, driver_arrived=True)
    assert checks.rules_for(b, NOW) == []


@pytest.mark.parametrize("status", ["cancelled", "completed"])
def test_cancelled_and_completed_bookings_are_ignored(status):
    assert checks.rules_for(booking(status=status), NOW) == []


def test_the_reason_names_the_rule_and_the_reference():
    b = booking(minutes_from_now=12)
    assert "driver" in checks.reason_for("missing-ack", b, NOW)
    assert "NL-ABC123" in checks.reason_for("missing-ack", b, NOW)
    arrival = checks.reason_for("driver-arrival", b, NOW)
    assert "arrival" in arrival and "12 min" in arrival


# ---------------------------------------------------------------- running it

@pytest.fixture
def written(monkeypatch):
    calls = []

    async def fake_create(**kwargs):
        # Model the unique open_key: a repeat writes nothing and returns None. Check the
        # duplicate BEFORE recording, or the fake would count rows MySQL never made.
        key = kwargs.get("open_key")
        if any(c.get("open_key") == key for c in calls):
            return None
        calls.append(kwargs)
        return len(calls)

    async def fake_get(case_id):
        return {"id": case_id, "light": "RED", "origin": "check",
                "booking_reference": calls[case_id - 1].get("booking_reference")}

    async def no_email(case):
        return None

    async def fake_by_key(open_key):
        found = next((c for c in calls if c.get("open_key") == open_key), None)
        return {"id": 1, **found} if found else None

    async def no_stamp(*a, **k):
        return None

    monkeypatch.setattr(checks.cases, "create_case", fake_create)
    monkeypatch.setattr(checks.cases, "get_case", fake_get)
    monkeypatch.setattr(checks.cases, "get_case_by_open_key", fake_by_key)
    monkeypatch.setattr(checks.cases, "set_reminder", no_stamp)
    async def no_claim(*a, **k):
        return True

    async def no_latest(booking_id):
        return None

    monkeypatch.setattr(checks.notify, "notify_red", no_email)
    monkeypatch.setattr(checks.db, "execute", no_stamp)
    monkeypatch.setattr(checks.reminder_log, "claim", no_claim)
    monkeypatch.setattr(checks.reminder_log, "record", no_stamp)
    monkeypatch.setattr(checks.reminder_log, "latest_error", no_latest)
    return calls


@pytest.mark.asyncio
async def test_one_case_per_rule_per_booking(monkeypatch, written):
    # A picked-up booking: the acknowledgement grace has long passed and the arrival case
    # is due, so both rules genuinely apply. (At T-10 only the acknowledgement case would,
    # because arrival now waits until pickup.)
    rows = [booking(booking_id=1, reference="NL-A", minutes_from_now=-5,
                    driver_acked=True, passenger_acked=True)]

    async def fake_all(sql, args=()):
        return rows

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    result = await checks.run(NOW)

    assert result["created"] == 2, "after pickup with nobody arrived: one arrival case each"
    assert all(c["light"] == "RED" and c["origin"] == "check" for c in written)
    assert all(c["booking_reference"] == "NL-A" for c in written)


@pytest.mark.asyncio
async def test_running_twice_adds_nothing(monkeypatch, written):
    async def fake_all(sql, args=()):
        return [booking(booking_id=1, minutes_from_now=30, driver_arrived=True)]

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    first = await checks.run(NOW)
    second = await checks.run(NOW)
    assert first["created"] >= 1
    assert second["created"] == 0, "the unique open_key is the dedupe"
    assert len({c["open_key"] for c in written}) == len(written)


@pytest.mark.asyncio
async def test_one_query_for_the_whole_page_open(monkeypatch, written):
    calls = {"n": 0}

    async def fake_all(sql, args=()):
        calls["n"] += 1
        return [booking(booking_id=i, minutes_from_now=20) for i in range(50)]

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    await checks.run(NOW)
    # One query for the upcoming trips, one for the after-trip feedback and one for the
    # booking confirmations still owed: never one per booking.
    assert calls["n"] == 3, "a busy morning must not be 50 separate queries"


@pytest.mark.asyncio
async def test_the_query_only_looks_at_upcoming_bookings(monkeypatch):
    seen = {}

    async def fake_all(sql, args=()):
        seen.setdefault("sql", " ".join(sql.split()))   # the first query: the upcoming trips
        seen.setdefault("args", args)
        return []

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    await checks.run(NOW)
    assert "pickup_at >= %s" in seen["sql"] and "pickup_at < %s" in seen["sql"]
    # From 30 minutes back (2 Dec 2026), so the arrival cases that open at pickup are still
    # seen on the next run; before, a pickup that had just passed was never read again.
    assert seen["args"] == (NOW - timedelta(minutes=30), NOW + timedelta(minutes=60))
    assert "cancelled" in seen["sql"] and "completed" in seen["sql"]


@pytest.mark.asyncio
async def test_no_bookings_means_no_cases(monkeypatch, written):
    async def fake_all(sql, args=()):
        return []

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    assert (await checks.run(NOW))["created"] == 0
    assert written == []

# ------------------------------------------------- no driver / not confirmed (T-60)

def test_no_driver_is_its_own_rule_and_not_an_acknowledgement_case():
    """A trip with nobody driving is the problem; chasing acknowledgements is not."""
    fired = checks.rules_for(booking(driver_name=None), NOW)
    assert fired == ["no-driver"]


def test_no_driver_raises_even_when_both_acknowledged():
    fired = checks.rules_for(
        booking(driver_name=None, driver_acked=True, passenger_acked=True), NOW)
    assert fired == ["no-driver"], "acknowledging a trip with no driver does not fix it"


def test_a_pending_booking_is_its_own_rule_with_a_driver_assigned():
    fired = checks.rules_for(booking(status="pending"), NOW)
    assert fired == ["not-confirmed"]


def test_a_pending_booking_with_no_driver_reports_the_driver_first():
    """One thing to fix at a time: no driver is the blocking problem."""
    assert checks.rules_for(booking(status="pending", driver_name=None), NOW) == ["no-driver"]


def test_an_empty_driver_name_counts_as_no_driver():
    for value in ("", "   ", None):
        assert checks.rules_for(booking(driver_name=value), NOW) == ["no-driver"], repr(value)


def test_the_reasons_say_what_to_do():
    b = booking(driver_name=None)
    assert "no driver assigned" in checks.reason_for("no-driver", b, NOW)
    assert "NL-ABC123" in checks.reason_for("no-driver", b, NOW)
    p = booking(status="pending")
    assert "booking not confirmed" in checks.reason_for("not-confirmed", p, NOW)


def test_neither_new_rule_emails_anyone(monkeypatch, written):
    """No driver means nobody to write to, and a pending booking is the office's own job."""
    monkeypatch.setattr(checks.reminders, "send", _explode)
    rows = [booking(driver_name=None, booking_id=1, reference="NL-A"),
            booking(status="pending", booking_id=2, reference="NL-B")]
    _stub_candidates(monkeypatch, rows)

    result = await_run(NOW)
    assert result["created"] == 2
    assert result["reminded"] == 0


def test_the_case_records_the_booking_status(monkeypatch, written):
    _stub_candidates(monkeypatch, [booking(status="pending")])
    await_run(NOW)
    assert written[0]["booking_status"] == "pending"


async def _explode(*a, **k):
    raise AssertionError("no reminder should be sent for this rule")


def _stub_candidates(monkeypatch, rows):
    async def fake_all(sql, args=()):
        return rows
    monkeypatch.setattr(checks.db, "fetch_all", fake_all)


def await_run(now):
    import asyncio
    return asyncio.run(checks.run(now, "https://x"))


# ------------------------------------------- safe to call every five minutes (#11)

@pytest.mark.asyncio
async def test_repeated_runs_create_nothing_new(monkeypatch):
    """The scheduler calls this every five minutes; a quiet interval must be quiet."""
    import reminders as r
    made, sent = [], []
    claimed = set()

    async def fake_candidates(now):
        return [{"booking_id": 12, "reference": "NL-A", "status": "confirmed",
                 # 30 minutes out: the acknowledgement case has opened, the reminder has
                 # gone, and nothing else is due yet.
                 "pickup_at": now + timedelta(minutes=30), "driver_name": "Ravi",
                 "driver_email": "d@x.sg", "customer_email": "c@x.sg",
                 "driver_acked_at": None, "passenger_acked_at": None,
                 "driver_arrived_at": None}]

    async def fake_create(**kwargs):
        if any(c.get("open_key") == kwargs["open_key"] for c in made):
            return None
        made.append(kwargs)
        return len(made)

    async def fake_send(booking, kind, base_url):
        sent.append(kind)
        return r.Outcome(attempted=["driver"], skipped=[], failed=False, error=None)

    async def claim(booking_id, kind, at):
        key = (booking_id, kind)
        if key in claimed:
            return False
        claimed.add(key)
        return True

    monkeypatch.setattr(checks, "candidates", fake_candidates)
    monkeypatch.setattr(checks, "feedback_candidates", lambda now: _coro([]))
    monkeypatch.setattr(checks.cases, "create_case", fake_create)
    monkeypatch.setattr(checks.cases, "get_case", lambda cid: _coro({"id": 1, "light": "RED"}))
    monkeypatch.setattr(checks.cases, "set_reminder", lambda *a: _coro(None))
    monkeypatch.setattr(checks.notify, "notify_red", lambda c: _coro(None))
    monkeypatch.setattr(checks.reminders, "send", fake_send)
    monkeypatch.setattr(checks.reminder_log, "claim", claim)
    monkeypatch.setattr(checks.reminder_log, "record", lambda *a: _coro(None))
    monkeypatch.setattr(checks.reminder_log, "latest_error", lambda b: _coro(None))

    first = await checks.run(NOW, "https://x")
    second = await checks.run(NOW + timedelta(minutes=5), "https://x")

    assert first["created"] == 1 and first["reminded"] >= 1
    assert len(made) == 1, "a second run within the window adds no case"
    assert len(sent) == len(set(sent)), "and sends no reminder twice"


async def _coro(value):
    return value


# ------------------------------------------------------- the grace periods (#grace)

@pytest.mark.parametrize("minutes, expected", [
    (60, []),                     # exactly T-60: the request goes, no case
    (50, []),                     # inside the grace
    (46, []),
    (45, ["missing-ack"]),        # the first minute a case may open
    (44, ["missing-ack"]),
    (30, ["missing-ack"]),
])
def test_acknowledgement_opens_a_case_only_after_its_grace(minutes, expected):
    """Request at T-60, case at T-45. Nothing is flagged inside the window."""
    fired = checks.rules_for(booking(minutes_from_now=minutes, driver_arrived=True), NOW)
    assert fired == expected


@pytest.mark.parametrize("minutes, expected", [
    (15, []),                     # exactly T-15: the arrival request goes, no case
    (10, []),
    (5, []),                      # inside the grace — the driver may still be arriving
    (1, []),
    (0, ["driver-arrival", "passenger-arrival"]),      # cases open at pickup, one per person
])
def test_arrival_opens_a_case_only_at_pickup(minutes, expected):
    fired = checks.rules_for(
        booking(minutes_from_now=minutes, driver_acked=True, passenger_acked=True,
                driver_arrived=False),
        NOW,
    )
    assert fired == expected


def test_the_two_grace_periods_do_not_leak_into_each_other():
    """At T-50, an unacknowledged trip is quiet; at T-5, an unarrived driver is quiet."""
    quiet_ack = booking(minutes_from_now=50, driver_arrived=True)
    assert checks.rules_for(quiet_ack, NOW) == []

    quiet_arrival = booking(minutes_from_now=5, driver_acked=True, passenger_acked=True)
    assert checks.rules_for(quiet_arrival, NOW) == []


def test_a_reminder_is_due_before_its_case_may_open():
    """The point of the split: the ask happens while the escalation is still waiting."""
    b = booking(minutes_from_now=60)
    assert "missing-ack" in checks.reminders_due(b, NOW), "the request goes at T-60"
    assert checks.rules_for(b, NOW) == [], "but no case yet"


def test_the_arrival_reminder_is_due_at_fifteen_but_its_case_is_not():
    b = booking(minutes_from_now=15, driver_acked=True, passenger_acked=True)
    assert "driver-arrival" in checks.reminders_due(b, NOW)
    assert checks.rules_for(b, NOW) == []


def test_an_already_acknowledged_trip_gets_no_ack_reminder():
    b = booking(minutes_from_now=55, driver_acked=True, passenger_acked=True)
    assert checks.reminders_due(b, NOW) == []


def test_no_reminder_once_pickup_has_passed():
    b = booking(minutes_from_now=-1)
    assert checks.reminders_due(b, NOW) == []


# ------------------------------------------- the four boundaries, as asked for (#grace)

def test_t_minus_50_opens_no_case_but_t_minus_44_does():
    """The acknowledgement grace, stated exactly as the request sets it."""
    at_50 = booking(minutes_from_now=50, driver_arrived=True)
    at_44 = booking(minutes_from_now=44, driver_arrived=True)
    assert checks.rules_for(at_50, NOW) == [], "T-50 is inside the grace"
    assert checks.rules_for(at_44, NOW) == ["missing-ack"], "T-44 is past it"


def test_t_minus_5_opens_no_arrival_case_but_pickup_does():
    """The arrival grace, stated exactly as the request sets it."""
    at_5 = booking(minutes_from_now=5, driver_acked=True, passenger_acked=True)
    at_0 = booking(minutes_from_now=0, driver_acked=True, passenger_acked=True)
    assert checks.rules_for(at_5, NOW) == [], "T-5 is inside the grace"
    assert checks.rules_for(at_0, NOW) == ["driver-arrival", "passenger-arrival"], "pickup is the deadline"


def test_the_ack_request_still_goes_at_t_minus_60_despite_the_grace():
    """The grace delays the *case*, never the request."""
    b = booking(minutes_from_now=60, driver_arrived=True)
    assert checks.reminders_due(b, NOW) == ["missing-ack"]
    assert checks.rules_for(b, NOW) == []


def test_the_arrival_request_still_goes_at_t_minus_15_despite_the_grace():
    b = booking(minutes_from_now=15, driver_acked=True, passenger_acked=True)
    assert checks.reminders_due(b, NOW) == ["driver-arrival"]
    assert checks.rules_for(b, NOW) == []


# ------------------------------------------- passenger arrival and feedback (2 Dec 2026)

def test_only_the_person_missing_gets_an_arrival_case():
    driver_only = booking(minutes_from_now=0, driver_acked=True, passenger_acked=True,
                          driver_arrived=True, passenger_arrived=False)
    assert checks.rules_for(driver_only, NOW) == ["passenger-arrival"]
    passenger_only = booking(minutes_from_now=0, driver_acked=True, passenger_acked=True,
                             driver_arrived=False, passenger_arrived=True)
    assert checks.rules_for(passenger_only, NOW) == ["driver-arrival"]


def test_the_arrival_request_goes_while_either_has_not_arrived():
    b = booking(minutes_from_now=10, driver_acked=True, passenger_acked=True,
                driver_arrived=True, passenger_arrived=False)
    assert "driver-arrival" in checks.reminders_due(b, NOW)
    both = booking(minutes_from_now=10, driver_acked=True, passenger_acked=True, driver_arrived=True)
    assert checks.reminders_due(both, NOW) == []


def test_a_just_passed_pickup_still_opens_its_arrival_case(monkeypatch, written):
    """The lookback fix: pickup 4 minutes ago, nobody arrived, on the next 5-minute run."""
    rows = [booking(booking_id=3, minutes_from_now=-4, driver_acked=True, passenger_acked=True)]

    async def fake_all(sql, args=()):
        return rows if "acknowledged_at" in sql else []

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    result = asyncio_run(checks.run(NOW, "https://x"))
    assert {c["open_key"] for c in written} == {"check:3:driver-arrival", "check:3:passenger-arrival"}
    assert result["created"] == 2


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


@pytest.mark.parametrize("hours_ago, due", [(1, False), (2, True), (10, True), (24, True), (25, False)])
def test_feedback_is_asked_from_two_hours_after_pickup_for_a_day(hours_ago, due):
    b = {"status": "completed", "pickup_at": NOW - timedelta(hours=hours_ago),
         "driver_rated_at": None, "passenger_rated_at": None}
    assert checks.feedback_due(b, NOW) is due


def test_feedback_is_not_asked_once_both_rated_or_when_cancelled():
    rated = {"status": "completed", "pickup_at": NOW - timedelta(hours=3),
             "driver_rated_at": NOW, "passenger_rated_at": NOW}
    assert checks.feedback_due(rated, NOW) is False
    cancelled = {"status": "cancelled", "pickup_at": NOW - timedelta(hours=3),
                 "driver_rated_at": None, "passenger_rated_at": None}
    assert checks.feedback_due(cancelled, NOW) is False


def test_ack_wording_says_who_and_case_has_contacts():
    """3 Dec 2026: 'no driver, passenger acknowledgement' read as 'no driver' in the alert email."""
    base = {"reference": "NL-ABC123", "pickup_at": NOW + timedelta(minutes=40),
            "driver_acked_at": None, "passenger_acked_at": None}
    assert checks.reason_for("missing-ack", base, NOW).startswith(
        "neither the driver nor the passenger has acknowledged — NL-ABC123")
    assert checks.reason_for("missing-ack", {**base, "passenger_acked_at": NOW}, NOW).startswith(
        "the driver has not acknowledged")
    assert checks.reason_for("missing-ack", {**base, "driver_acked_at": NOW}, NOW).startswith(
        "the passenger has not acknowledged")
    who = checks.contacts({"driver_name": "darren neo", "driver_phone": "+6596191711",
                           "customer_name": "Pang Chin Tiong", "customer_phone": "81235220"})
    assert who == "Driver darren neo +6596191711; Passenger Pang Chin Tiong 81235220"
    assert checks.contacts({}) is None


def test_alert_email_has_a_full_link(monkeypatch):
    import notify
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    text = notify.body({"light": "RED", "origin": "check", "reason": "x", "message": "y"})
    assert "Open the queue: https://book.nanyanglimousine.com/admin/cases" in text
