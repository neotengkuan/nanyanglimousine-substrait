"""Reminder emails: who gets one, what it says, and the once-only guarantee.

The failures that matter here are the quiet ones — a reminder sent twice, a reminder sent
to someone who already acknowledged, or a driver handed the passenger's link — so most of
these are about *who* and *how many times*, not about SMTP mechanics (which notify.py's
tests already cover).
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
import reminders  # noqa: E402

NOW = datetime(2026, 11, 25, 18, 0)
BASE = "https://nanyang.example"


def booking(minutes=30, driver_acked=False, passenger_acked=False, driver_arrived=False,
            driver_email="ravi@example.com", customer_email="amelia@example.com",
            acc_stamp=None, arr_stamp=None, status="confirmed", booking_id=7):
    return {
        "booking_id": booking_id, "reference": "NL-ABC123", "status": status,
        "pickup_at": NOW + timedelta(minutes=minutes),
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "vehicle_key": "toyota_alphard_vellfire", "driver_name": "Ravi Kumar",
        "driver_email": driver_email, "customer_email": customer_email,
        "driver_acked_at": NOW if driver_acked else None,
        "passenger_acked_at": NOW if passenger_acked else None,
        "driver_arrived_at": NOW if driver_arrived else None,
        "reminder_ack_sent_at": acc_stamp,
        "reminder_arrival_sent_at": arr_stamp,
    }


@pytest.fixture
def mail(monkeypatch):
    """Capture every message instead of sending; pretend Gmail is configured."""
    sent = []

    def fake_send(user, password, message):
        sent.append({"from": user, "to": message["To"],
                     "subject": message["Subject"], "body": message.get_content()})

    monkeypatch.setattr(reminders.notify, "_send", fake_send)
    monkeypatch.setenv("GMAIL_USER", "office@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "app-password")
    monkeypatch.setattr(reminders.acks, "ensure_tokens",
                        lambda bid: _coro({"driver": "D" * 43, "passenger": "P" * 43}))
    return sent


# ------------------------------------------------------------- who is reminded

def test_at_sixty_minutes_both_roles_are_mailed_their_own_link():
    wanted = reminders.recipients_wanted(booking(minutes=55), reminders.KIND_ACK)
    assert [r[0] for r in wanted] == ["driver", "passenger"]


def test_someone_who_has_acknowledged_is_not_reminded():
    wanted = reminders.recipients_wanted(
        booking(driver_acked=True, passenger_acked=True), reminders.KIND_ACK)
    assert wanted == []


def test_only_the_missing_side_is_reminded():
    wanted = reminders.recipients_wanted(booking(driver_acked=True), reminders.KIND_ACK)
    assert [r[0] for r in wanted] == ["passenger"]


def test_the_arrival_reminder_goes_to_both_until_each_has_arrived():
    """Since 2 Dec 2026 the passenger also presses "I've arrived" at the pickup point."""
    wanted = reminders.recipients_wanted(booking(minutes=10), reminders.KIND_ARRIVAL)
    assert [r[0] for r in wanted] == ["driver", "passenger"]
    b = booking(minutes=10)
    b["passenger_arrived_at"] = NOW
    assert [r[0] for r in reminders.recipients_wanted(b, reminders.KIND_ARRIVAL)] == ["driver"]


def test_a_person_with_no_address_is_reported_as_skipped():
    wanted = reminders.recipients_wanted(
        booking(driver_email=None), reminders.KIND_ACK)
    assert ("driver", None) in wanted, "the booking still needs a decision about the driver"


# ----------------------------------------------------------------- the messages

@pytest.mark.asyncio
async def test_the_driver_and_passenger_get_different_links(mail):
    outcome = await reminders.send(booking(minutes=55), reminders.KIND_ACK, BASE)

    assert outcome.failed is False
    assert len(mail) == 2
    by_to = {m["to"]: m for m in mail}
    driver = by_to["ravi@example.com"]["body"]
    passenger = by_to["amelia@example.com"]["body"]
    assert f"{BASE}/ack/{'D' * 43}" in driver
    assert f"{BASE}/ack/{'P' * 43}" in passenger
    assert "P" * 43 not in driver, "the driver must not be handed the passenger's link"
    assert "D" * 43 not in passenger


@pytest.mark.asyncio
async def test_the_ack_email_carries_the_booking_details(mail):
    await reminders.send(booking(minutes=55), reminders.KIND_ACK, BASE)
    body = next(m for m in mail if m["to"] == "ravi@example.com")["body"]
    assert "NL-ABC123" in body
    assert "2026-11-25 18:55" in body
    assert "Marina Bay Sands" in body
    assert "SGT" in body, "the pickup time needs its timezone said out loud"


@pytest.mark.asyncio
async def test_the_arrival_email_asks_for_arrival_not_acknowledgement(mail):
    await reminders.send(
        booking(minutes=10, driver_acked=True, passenger_acked=True),
        reminders.KIND_ARRIVAL, BASE)
    by_to = {m["to"]: m for m in mail}
    assert set(by_to) == {"ravi@example.com", "amelia@example.com"}
    for message in mail:
        assert "arrived" in message["body"].lower()
        assert "Arrival" in message["subject"]
        assert "#details" in message["body"], "every reminder carries the update-details link"
    assert "chauffeur is on the way" in by_to["amelia@example.com"]["body"]


@pytest.mark.asyncio
async def test_nobody_is_mailed_when_the_booking_is_fully_acknowledged(mail):
    outcome = await reminders.send(
        booking(driver_acked=True, passenger_acked=True), reminders.KIND_ACK, BASE)
    assert outcome.attempted == []
    assert mail == []


# -------------------------------------------------------------------- failures

@pytest.mark.asyncio
async def test_one_recipient_failing_does_not_stop_the_other(mail, monkeypatch):
    calls = {"n": 0}

    def flaky(user, password, message):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("temporary failure")
        mail.append({"to": message["To"], "body": message.get_content()})

    monkeypatch.setattr(reminders.notify, "_send", flaky)
    outcome = await reminders.send(booking(), reminders.KIND_ACK, BASE)

    assert outcome.failed is True
    assert len(mail) == 1, "the second recipient is still mailed"
    assert "temporary failure" in outcome.error


@pytest.mark.asyncio
async def test_unconfigured_email_fails_without_raising(mail, monkeypatch):
    monkeypatch.delenv("GMAIL_USER", raising=False)
    outcome = await reminders.send(booking(), reminders.KIND_ACK, BASE)
    assert outcome.failed is True
    assert "not configured" in outcome.error
    assert mail == []


@pytest.mark.asyncio
async def test_the_app_password_never_reaches_the_error(mail, monkeypatch):
    # The password must be the one actually configured: redaction strips *that* value,
    # and a test using any other string would prove nothing.
    password = "abcd efgh ijkl mnop"
    monkeypatch.setenv("GMAIL_APP_PASSWORD", password)

    def boom(user, pw, message):
        raise RuntimeError(f"535 auth failed for {pw}")

    monkeypatch.setattr(reminders.notify, "_send", boom)
    outcome = await reminders.send(booking(), reminders.KIND_ACK, BASE)
    assert password not in (outcome.error or "")
    assert "***" in outcome.error


# ------------------------------------------------ never twice, via the check

@pytest.fixture
def world(monkeypatch, mail):
    """A stubbed booking table plus the case writes, so run() can be observed."""
    stamps = {}
    cases_made = []
    reminders_recorded = []

    async def fake_candidates(now):
        return [booking(**state.get("booking", {}))]

    async def fake_create(**kwargs):
        cases_made.append(kwargs)
        return True and (len(cases_made) + 100)

    async def fake_get(case_id):
        return {"id": case_id, "light": "RED", "origin": "check"}

    async def fake_by_key(open_key):
        return {"id": 101}

    async def fake_set_reminder(case_id, state, error):
        reminders_recorded.append((case_id, state, error))

    # Reminders are claimed and recorded in booking_reminders now, not on the booking.
    async def fake_claim(booking_id, kind, at):
        if kind in stamps:
            return False
        stamps[kind] = at
        return True

    outcomes = []

    async def fake_record(booking_id, kind, state, error):
        outcomes.append((kind, state, error))

    async def no_latest(booking_id):
        return None

    async def no_email(case):
        return None

    state = {"booking": {}}
    monkeypatch.setattr(checks, "candidates", fake_candidates)
    monkeypatch.setattr(checks, "feedback_candidates", lambda now: _coro([]))
    monkeypatch.setattr(checks.cases, "create_case", fake_create)
    monkeypatch.setattr(checks.cases, "get_case", fake_get)
    monkeypatch.setattr(checks.cases, "get_case_by_open_key", fake_by_key)
    monkeypatch.setattr(checks.cases, "set_reminder", fake_set_reminder)
    monkeypatch.setattr(checks.notify, "notify_red", no_email)
    monkeypatch.setattr(checks.reminder_log, "claim", fake_claim)
    monkeypatch.setattr(checks.reminder_log, "record", fake_record)
    monkeypatch.setattr(checks.reminder_log, "latest_error", no_latest)
    return {"state": state, "stamps": stamps, "cases": cases_made,
            "recorded": reminders_recorded, "outcomes": outcomes}


@pytest.mark.asyncio
async def test_the_ack_reminder_is_sent_once_and_stamped(world, mail):
    result = await checks.run(NOW, BASE)

    assert result["reminded"] == 1
    assert len(mail) == 2, "driver and passenger"
    assert reminders.KIND_ACK in world["stamps"]


@pytest.mark.asyncio
async def test_a_second_run_does_not_mail_again(world, mail):
    """The stamp is what makes this safe when the page polls every five minutes."""
    await checks.run(NOW, BASE)
    first = len(mail)
    world["state"]["booking"] = {"acc_stamp": NOW}    # as the first run left the row

    result = await checks.run(NOW + timedelta(minutes=5), BASE)
    assert result["reminded"] == 0
    assert len(mail) == first


@pytest.mark.asyncio
async def test_a_failed_send_is_still_stamped_and_recorded_on_the_case(world, mail):
    """Retrying a broken Gmail login every five minutes is the blast the rule prevents."""
    def boom(user, pw, message):
        raise OSError("connection refused")

    import reminders as r
    original = r.notify._send
    r.notify._send = boom
    try:
        result = await checks.run(NOW, BASE)
    finally:
        r.notify._send = original

    assert result["reminded"] == 1, "it was attempted"
    assert reminders.KIND_ACK in world["stamps"], "claimed even though it failed"
    # The case does not exist yet (it opens at T-45), so the outcome is recorded on the
    # reminder itself and inherited by the case when it opens.
    state, error = [(s, e) for _, s, e in world["outcomes"]][0]
    assert state == "failed" and "connection refused" in error


@pytest.mark.asyncio
async def test_with_no_address_the_reminder_waits_rather_than_burning_its_stamp(world, mail):
    """Adding the address later must still get the reminder on the next check."""
    world["state"]["booking"] = {"driver_email": None, "customer_email": None}

    result = await checks.run(NOW, BASE)
    assert result["reminded"] == 0
    assert reminders.KIND_ACK not in world["stamps"]

    world["state"]["booking"] = {}
    result = await checks.run(NOW + timedelta(minutes=5), BASE)
    assert result["reminded"] == 1
    assert len(mail) == 2


@pytest.mark.asyncio
async def test_no_base_url_records_the_problem_and_sends_nothing(world, mail):
    result = await checks.run(NOW, None)
    assert result["reminded"] == 0
    assert mail == []
    assert any(s == "failed" and "base URL" in (e or "") for _, s, e in world["outcomes"])
    assert reminders.KIND_ACK not in world["stamps"], "not stamped, so it can still go"


@pytest.mark.asyncio
async def test_the_arrival_reminder_fires_inside_fifteen_minutes(world, mail):
    world["state"]["booking"] = {
        "minutes": 10, "driver_acked": True, "passenger_acked": True,
    }
    result = await checks.run(NOW, BASE)

    assert result["reminded"] == 1
    assert reminders.KIND_ARRIVAL in world["stamps"]
    assert sorted(m["to"] for m in mail) == ["amelia@example.com", "ravi@example.com"]


@pytest.mark.asyncio
async def test_the_arrival_reminder_does_not_fire_at_thirty_minutes(world, mail):
    world["state"]["booking"] = {
        "minutes": 30, "driver_acked": True, "passenger_acked": True,
    }
    await checks.run(NOW, BASE)
    assert mail == []


async def _coro(value):
    return value

# ------------------------------------------------------- feedback (2 Dec 2026)

@pytest.mark.asyncio
async def test_the_feedback_email_asks_for_stars_from_both(mail):
    b = booking(minutes=-180)
    b["driver_rated_at"] = None
    b["passenger_rated_at"] = None
    outcome = await reminders.send(b, reminders.KIND_FEEDBACK, BASE)
    assert outcome.failed is False
    assert sorted(m["to"] for m in mail) == ["amelia@example.com", "ravi@example.com"]
    for message in mail:
        assert "1 to 5 stars" in message["body"]
        assert "How was your trip" in message["subject"]


def test_feedback_skips_whoever_has_rated():
    b = booking(minutes=-180)
    b["driver_rated_at"] = NOW
    b["passenger_rated_at"] = None
    assert [r[0] for r in reminders.recipients_wanted(b, reminders.KIND_FEEDBACK)] == ["passenger"]


def test_the_ack_email_carries_the_details_link():
    body = reminders.ack_body(booking(), "passenger", f"{BASE}/ack/{'P' * 43}")
    assert f"{BASE}/ack/{'P' * 43}#details" in body
