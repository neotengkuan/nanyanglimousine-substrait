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
            driver_name="Ravi Kumar"):
    return {
        "booking_id": booking_id,
        "reference": reference,
        "status": status,
        "pickup_at": NOW + timedelta(minutes=minutes_from_now),
        "driver_acked_at": NOW if driver_acked else None,
        "passenger_acked_at": NOW if passenger_acked else None,
        "driver_arrived_at": NOW if driver_arrived else None,
        # Columns the real candidate query returns; reminders read them.
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "vehicle_key": "toyota_alphard_vellfire", "driver_name": driver_name,
        "driver_email": None, "customer_email": None,
        "reminder_ack_sent_at": None, "reminder_arrival_sent_at": None,
    }


# ------------------------------------------------------------------- windows

@pytest.mark.parametrize(
    "minutes_from_now, expected",
    [
        (-1, []),                                  # pickup has passed
        (0, ["missing-ack", "driver-arrival"]),    # exactly now: both windows are open
        (14, ["missing-ack", "driver-arrival"]),   # inside 15
        (15, ["missing-ack"]),                     # exactly 15: arrival window is (now, +15)
        (59, ["missing-ack"]),
        (60, []),                                  # exactly 60: outside the 60-minute rule
        (90, []),
    ],
)
def test_both_rules_are_before_pickup(minutes_from_now, expected):
    assert checks.rules_for(booking(minutes_from_now=minutes_from_now), NOW) == expected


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
    window (T-10), a fully acknowledged trip still trips the arrival rule."""
    b = booking(minutes_from_now=10, driver_acked=True, passenger_acked=True,
                driver_arrived=False)
    assert checks.rules_for(b, NOW) == ["driver-arrival"]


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
    monkeypatch.setattr(checks.notify, "notify_red", no_email)
    monkeypatch.setattr(checks.db, "execute", no_stamp)
    return calls


@pytest.mark.asyncio
async def test_one_case_per_rule_per_booking(monkeypatch, written):
    rows = [booking(booking_id=1, reference="NL-A", minutes_from_now=10)]

    async def fake_all(sql, args=()):
        return rows

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    result = await checks.run(NOW)

    assert result["created"] == 2, "at T-10 both rules fire"
    keys = sorted(c["open_key"] for c in written)
    assert keys == ["check:1:driver-arrival", "check:1:missing-ack"]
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
    assert calls["n"] == 1, "a busy morning must not be 50 separate queries"


@pytest.mark.asyncio
async def test_the_query_only_looks_at_upcoming_bookings(monkeypatch):
    seen = {}

    async def fake_all(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        seen["args"] = args
        return []

    monkeypatch.setattr(checks.db, "fetch_all", fake_all)
    await checks.run(NOW)
    assert "pickup_at >= %s" in seen["sql"] and "pickup_at < %s" in seen["sql"]
    assert seen["args"] == (NOW, NOW + timedelta(minutes=60))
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
