"""The public acknowledgement endpoints: what they show, when they refuse, what they write.

Stubbed database and stubbed Jev, so the boundaries — T-30 min, pickup + 2 h, replay — are
asserted exactly rather than approximately.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import acks  # noqa: E402
import cases_ack  # noqa: E402
import jev  # noqa: E402

# Relative to the moment the test runs, not a fixed date: a hard-coded pickup stops being
# "in the future" within hours, and the link-expiry rule then turns every assertion into a
# 410. These tests are about the page, not about today's date.
#
# In the *service* timezone, not the container's. The app compares a pickup against UTC+8
# wall-clock; a fixture built from `datetime.now()` on a UTC box is eight hours behind and
# every "future" pickup reads as long past.
NOW = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
PICKUP = NOW + timedelta(hours=1)
TOKEN = "T" * 43


def summary(role="driver", acknowledged_at=None, arrived_at=None, pickup=PICKUP):
    return {
        "booking_id": 7, "reference": "NL-ABC123", "service_type": "point_to_point",
        # A real datetime: the route formats it. (An ISO *string* here was the first
        # fixture bug — it made the route's datetime arithmetic fail, not the app.)
        "vehicle_key": "toyota_alphard_vellfire", "pickup_at": pickup,
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "passengers": 2, "flight_number": None, "status": "confirmed", "role": role,
        "acknowledged_at": acknowledged_at, "arrived_at": arrived_at, "feedback_light": None,
    }


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(acks, "now", lambda: NOW)
    return TestClient(main.app)


@pytest.fixture
def case_store(monkeypatch):
    calls = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        return len(calls)

    async def fake_get(case_id):
        row = calls[case_id - 1]
        return {"id": case_id, "light": "AMBER", "origin": "ack", **row}

    async def no_email(case):
        return None

    monkeypatch.setattr(cases_ack.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_ack.cases, "get_case", fake_get)
    monkeypatch.setattr(cases_ack.notify, "notify_red", no_email)
    return calls


def answers(intent="booking", urgency=1.0, mood=0.0, send_now=0.02):
    return {
        "intent": jev.Answer(intent, 0.95, {"complaint": 0.02}),
        "urgency": jev.Answer(urgency, 0.9),
        "mood": jev.Answer(mood, 0.9),
        "send_now": jev.Answer(send_now, None),
    }


def _serve(monkeypatch, row, acknowledged=(None, None)):
    """Wire the four database calls the ack routes make.

    Times come back as ISO strings, exactly as `acks.resolve` formats them — a fake that
    returns datetimes would let a route pass here and fail in production.
    """
    state = {"ack": acknowledged[0], "arrived": acknowledged[1]}

    def iso(value):
        return value.strftime("%Y-%m-%dT%H:%M:%S") if isinstance(value, datetime) else value

    async def fake_resolve(token):
        return {
            **row,
            "acknowledged_at": iso(state["ack"]),
            "arrived_at": iso(state["arrived"]),
        }

    async def fake_acknowledge(booking_id, role, feedback=None):
        # Model the real write: the first call stamps the time, a replay keeps it.
        if state["ack"] is None:
            state["ack"] = NOW
        return state["ack"]

    async def fake_arrive(booking_id, role="driver"):
        return state["arrived"]

    async def fake_set_light(*a, **k):
        return 1

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "voided_reason", not_voided)
    monkeypatch.setattr(acks, "resolve", fake_resolve)
    monkeypatch.setattr(acks, "acknowledge", fake_acknowledge)
    monkeypatch.setattr(acks, "arrive", fake_arrive)
    monkeypatch.setattr(acks, "set_feedback_light", fake_set_light)
    return state


# -------------------------------------------------------------------- reading

def test_the_page_shows_one_booking_and_no_contact_details(client, monkeypatch):
    _serve(monkeypatch, summary())
    body = client.get(f"/api/ack/{TOKEN}").json()
    assert body["reference"] == "NL-ABC123"
    assert body["pickup_location"] == "Marina Bay Sands"
    assert not {"customer_name", "customer_email", "customer_phone", "admin_notes"} & set(body)


def test_an_unknown_token_is_a_404(client, monkeypatch):
    async def fake_resolve(token):
        return None

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "voided_reason", not_voided)
    monkeypatch.setattr(acks, "resolve", fake_resolve)
    assert client.get("/api/ack/" + "x" * 43).status_code == 404


def test_an_unknown_and_a_too_short_token_look_the_same(client, monkeypatch):
    async def fake_resolve(token):
        return None

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "voided_reason", not_voided)
    monkeypatch.setattr(acks, "resolve", fake_resolve)
    unknown = client.get("/api/ack/" + "x" * 43)
    short = client.get("/api/ack/short")
    assert unknown.status_code == short.status_code == 404
    assert unknown.json() == short.json(), "a prober must not learn which one was never minted"


@pytest.mark.parametrize(
    "minutes, closed",
    # Minutes from pickup: acknowledging closes at pickup + 2 h (since 2 Dec 2026 the page
    # itself stays open for the after-trip rating, so it answers 200 with ack_closed).
    [(-120, False), (0, False), (119, False), (120, False), (121, True)],
)
def test_acknowledging_closes_two_hours_after_pickup(client, monkeypatch, minutes, closed):
    """At exactly pickup + 2 h acknowledging still works; a minute later it does not."""
    at = PICKUP + timedelta(minutes=minutes)
    monkeypatch.setattr(acks, "now", lambda: at)
    _serve(monkeypatch, summary())
    r = client.get(f"/api/ack/{TOKEN}")
    assert r.status_code == 200
    assert r.json()["ack_closed"] is closed


def test_the_link_itself_expires_seven_days_after_pickup(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP + timedelta(days=7, minutes=1))
    _serve(monkeypatch, summary())
    r = client.get(f"/api/ack/{TOKEN}")
    assert r.status_code == 410 and "7 days" in r.json()["detail"]


def test_the_expired_message_says_when_it_closed(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP + timedelta(hours=3))
    _serve(monkeypatch, summary())
    body = client.post(f"/api/ack/{TOKEN}", json={}).json()
    assert "2 hours after pickup" in body["detail"]


# --------------------------------------------------------------- can_arrive

@pytest.mark.parametrize(
    "minutes_from_pickup, can_arrive",
    [(-31, False), (-30, True), (0, True), (119, True)],
)
def test_the_arrival_button_opens_thirty_minutes_before_pickup(
    client, monkeypatch, minutes_from_pickup, can_arrive
):
    at = PICKUP + timedelta(minutes=minutes_from_pickup)
    monkeypatch.setattr(acks, "now", lambda: at)
    _serve(monkeypatch, summary(role="driver"), acknowledged=(NOW, None))
    assert client.get(f"/api/ack/{TOKEN}").json()["can_arrive"] is can_arrive


def test_the_passenger_gets_an_arrival_button_in_the_same_window(client, monkeypatch):
    """Since 2 Dec 2026 the passenger also presses "I've arrived" at the pickup point."""
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=10))
    _serve(monkeypatch, summary(role="passenger"), acknowledged=(None, None))
    assert client.get(f"/api/ack/{TOKEN}").json()["can_arrive"] is True
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=31))
    assert client.get(f"/api/ack/{TOKEN}").json()["can_arrive"] is False


# ------------------------------------------------------------- acknowledging

def test_acknowledging_records_the_time(client, monkeypatch, case_store):
    # Nothing acknowledged yet: `acknowledge` returns the time it just recorded.
    _serve(monkeypatch, summary(), acknowledged=(None, None))
    body = client.post(f"/api/ack/{TOKEN}", json={}).json()
    assert body["acknowledged_at"] == NOW.strftime("%Y-%m-%dT%H:%M:%S")
    assert body["already"] is False


def test_a_second_acknowledgement_reports_already_and_keeps_the_time(client, monkeypatch, case_store):
    # Already acknowledged: the route reports the original time and `already`.
    _serve(monkeypatch, summary(), acknowledged=(NOW, None))
    body = client.post(f"/api/ack/{TOKEN}", json={}).json()
    assert body["already"] is True
    assert body["acknowledged_at"] == NOW.strftime("%Y-%m-%dT%H:%M:%S")


def test_acknowledging_after_expiry_writes_nothing(client, monkeypatch, case_store):
    monkeypatch.setattr(acks, "now", lambda: PICKUP + timedelta(hours=3))
    _serve(monkeypatch, summary())
    r = client.post(f"/api/ack/{TOKEN}", json={"feedback": "the driver was rude"})
    assert r.status_code == 410
    assert case_store == []


# --------------------------------------------------------------------- arrival

def test_arrival_before_the_window_is_refused_and_writes_nothing(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=31))
    _serve(monkeypatch, summary(role="driver"))

    called = {"n": 0}
    import main

    async def fake_arrive_impl(booking_id):
        called["n"] += 1
        return NOW

    monkeypatch.setattr(acks, "arrive", fake_arrive_impl)
    r = client.post(f"/api/ack/{TOKEN}", json={"action": "arrive"})
    assert r.status_code == 409
    assert called["n"] == 0, "a driver cannot claim arrival early"


def test_arrival_inside_the_window_is_recorded(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=20))
    _serve(monkeypatch, summary(role="driver"))
    arrived = PICKUP - timedelta(minutes=20)

    async def fake_arrive_impl(booking_id, role="driver"):
        return arrived

    monkeypatch.setattr(acks, "arrive", fake_arrive_impl)
    body = client.post(f"/api/ack/{TOKEN}", json={"action": "arrive"}).json()
    assert body["arrived_at"] == (PICKUP - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%S")


def test_a_passenger_link_confirms_the_passengers_own_arrival(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=5))
    _serve(monkeypatch, summary(role="passenger"))
    roles = []

    async def fake_arrive(booking_id, role="driver"):
        roles.append(role)
        return PICKUP - timedelta(minutes=5)

    monkeypatch.setattr(acks, "arrive", fake_arrive)
    assert client.post(f"/api/ack/{TOKEN}", json={"action": "arrive"}).status_code == 200
    assert roles == ["passenger"], "the passenger's link records the passenger, never the driver"


def test_arrival_is_refused_before_its_window_for_either(client, monkeypatch):
    monkeypatch.setattr(acks, "now", lambda: PICKUP - timedelta(minutes=45))
    _serve(monkeypatch, summary(role="passenger"))
    assert client.post(f"/api/ack/{TOKEN}", json={"action": "arrive"}).status_code == 409


# -------------------------------------------------------------------- feedback

def test_user_friendly_feedback_creates_no_case(client, monkeypatch, case_store):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(intent="other"))
    _serve(monkeypatch, summary(), acknowledged=(NOW, None))
    client.post(f"/api/ack/{TOKEN}", json={"feedback": "Lovely ride, thank you!"})
    assert case_store == []


def test_feedback_worth_a_person_creates_a_case(client, monkeypatch, case_store):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="complaint", urgency=4.0, mood=2.0))
    _serve(monkeypatch, summary(role="driver"), acknowledged=(NOW, None))

    client.post(f"/api/ack/{TOKEN}", json={"feedback": "The driver never showed up."})
    (case,) = case_store
    assert case["origin"] == "ack"
    assert case["light"] == "RED"
    assert case["booking_reference"] == "NL-ABC123"
    assert case["message"] == "The driver never showed up."


def test_feedback_is_still_triaged_when_jev_is_unavailable(client, monkeypatch, case_store):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    _serve(monkeypatch, summary(), acknowledged=(None, None))

    body = client.post(f"/api/ack/{TOKEN}", json={"feedback": "something felt off"}).json()
    assert body["acknowledged_at"] == NOW.strftime("%Y-%m-%dT%H:%M:%S"), "the ack is recorded first"
    (case,) = case_store
    assert (case["light"], case["reason"]) == ("AMBER", "triage unavailable")


def _record_light(monkeypatch):
    """Capture what the feedback light is set to, instead of swallowing it."""
    seen = []

    async def fake_set_light(booking_id, role, light):
        seen.append(light)

    monkeypatch.setattr(acks, "set_feedback_light", fake_set_light)
    return seen


def test_the_feedback_light_is_a_light_the_column_can_hold(client, monkeypatch, case_store):
    """Regression: 'triaged' went into a VARCHAR(5) and 500'd after the ack was saved."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="complaint", urgency=4.0, mood=2.0))
    _serve(monkeypatch, summary(), acknowledged=(None, None))
    lights = _record_light(monkeypatch)

    client.post(f"/api/ack/{TOKEN}", json={"feedback": "the driver never showed up"})
    assert lights, "the light should be recorded for a kept case"
    assert lights[0] in ("RED", "AMBER", "GREEN")
    assert len(lights[0]) <= 5, "the column is VARCHAR(5)"


def test_a_failure_storing_the_light_never_fails_the_acknowledgement(client, monkeypatch, case_store):
    """The ack and the case are already saved; bookkeeping must not turn into a 500."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="complaint", urgency=4.0, mood=2.0))

    async def boom(booking_id, role, light):
        raise RuntimeError("Data too long for column 'feedback_light'")

    _serve(monkeypatch, summary(), acknowledged=(None, None))
    monkeypatch.setattr(acks, "set_feedback_light", boom)

    r = client.post(f"/api/ack/{TOKEN}", json={"feedback": "the driver never showed up"})
    assert r.status_code == 200
    assert r.json()["acknowledged_at"] == NOW.strftime("%Y-%m-%dT%H:%M:%S")
    assert len(case_store) == 1, "the case was still created"


def test_empty_feedback_creates_no_case(client, monkeypatch, case_store):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    _serve(monkeypatch, summary(), acknowledged=(NOW, None))
    client.post(f"/api/ack/{TOKEN}", json={"feedback": "   "})
    assert case_store == []


# ------------------------------------------------------- links for any booking

@pytest.fixture
def admin(monkeypatch):
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    return {"X-Admin-Passcode": "pw"}


def test_links_exist_for_a_booking_with_no_case(client, monkeypatch, admin):
    import main

    async def fake_one(sql, args=()):
        return {"id": 7}

    async def fake_tokens(booking_id):
        return {"driver": "D" * 43, "passenger": "P" * 43}

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(acks, "ensure_tokens", fake_tokens)

    body = client.get("/api/admin/cases/booking/7/links", headers=admin).json()
    assert body["driver"].endswith("/ack/" + "D" * 43)
    assert body["passenger"].endswith("/ack/" + "P" * 43)
    assert body["driver"] != body["passenger"]


def test_links_need_the_passcode(client, monkeypatch):
    import main

    # ADMIN_PASSCODE is module-level state; set it here rather than relying on an earlier
    # test's fixture (an unconfigured passcode answers 503, not 401).
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    assert client.get("/api/admin/cases/booking/7/links").status_code == 401


def test_links_for_a_missing_booking_are_a_404(client, monkeypatch, admin):
    import main

    async def fake_one(sql, args=()):
        return None

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    assert client.get("/api/admin/cases/booking/999/links", headers=admin).status_code == 404


class FakeRequest:
    """A request as the app sees it behind the ingress: plain HTTP, forwarded headers."""

    def __init__(self, headers=None, hostname="internal-backend"):
        self.headers = headers or {}

        class Url:
            pass

        url = Url()
        url.hostname = hostname
        self.url = url
        self.base_url = "http://internal-backend:8000/"


def test_the_configured_base_url_wins(monkeypatch):
    import main

    monkeypatch.setenv("APP_BASE_URL", "https://nanyang.example/")
    assert main._base_url(FakeRequest()) == "https://nanyang.example"


def test_links_are_https_even_though_the_app_sees_http(monkeypatch):
    """Found live: TLS ends at the ingress, so request.base_url said http:// and every
    acknowledgement link the app handed out would be blocked as mixed content."""
    import main

    monkeypatch.delenv("APP_BASE_URL", raising=False)
    request = FakeRequest(headers={
        "x-forwarded-proto": "https",
        "x-forwarded-host": "nanyang-limousine.dev.sctp-dsai-2.apps.pluto.substrait.build",
    })
    assert main._base_url(request) == (
        "https://nanyang-limousine.dev.sctp-dsai-2.apps.pluto.substrait.build"
    )


def test_a_forwarded_https_default_port_is_dropped(monkeypatch):
    import main

    monkeypatch.delenv("APP_BASE_URL", raising=False)
    request = FakeRequest(headers={
        "x-forwarded-proto": "https", "x-forwarded-host": "example.sg", "x-forwarded-port": "443",
    })
    assert main._base_url(request) == "https://example.sg"


def test_a_non_default_port_is_kept(monkeypatch):
    import main

    monkeypatch.delenv("APP_BASE_URL", raising=False)
    request = FakeRequest(headers={
        "x-forwarded-proto": "https", "x-forwarded-host": "example.sg", "x-forwarded-port": "8443",
    })
    assert main._base_url(request) == "https://example.sg:8443"


def test_without_forwarded_headers_it_still_says_https(monkeypatch):
    import main

    monkeypatch.delenv("APP_BASE_URL", raising=False)
    assert main._base_url(FakeRequest(hostname="example.sg")) == "https://example.sg"


def test_a_comma_separated_forwarded_value_takes_the_first(monkeypatch):
    import main

    monkeypatch.delenv("APP_BASE_URL", raising=False)
    request = FakeRequest(headers={
        "x-forwarded-proto": "https, http",
        "x-forwarded-host": "example.sg, proxy.internal",
    })
    assert main._base_url(request) == "https://example.sg"