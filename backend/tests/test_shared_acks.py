"""2 Dec 2026: after-trip rating, update-my-details, and shared acknowledgements with
Power Automate (Dataverse) and the chatbot API (DynamoDB).

No network and no database: the partners and the database calls are replaced, so each test
shows exactly what would be written and what would be sent on.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import acks  # noqa: E402
import sync_out  # noqa: E402

NOW = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
TOKEN = "T" * 43


def summary(role="passenger", pickup=None, rated_at=None):
    return {
        "booking_id": 7, "reference": "NL-ABC123", "external_ref": "LBS-20261202-0001",
        "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
        "pickup_at": pickup or NOW - timedelta(hours=3),
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "passengers": 2, "flight_number": None, "status": "completed", "role": role,
        "acknowledged_at": None, "arrived_at": None, "feedback_light": None,
        "rating": None, "rated_at": rated_at,
    }


@pytest.fixture
def sent(monkeypatch):
    """Every event that would go to Power Automate / DynamoDB."""
    events = []
    monkeypatch.setattr(sync_out, "send_soon", lambda body: events.append(body))
    return events


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(acks, "now", lambda: NOW)

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "voided_reason", not_voided)
    return TestClient(main.app)


def serve(monkeypatch, row):
    async def fake_resolve(token):
        return dict(row)
    monkeypatch.setattr(acks, "resolve", fake_resolve)


@pytest.fixture
def cases_made(monkeypatch):
    import main
    made = []

    async def fake_create(**kwargs):
        made.append(kwargs)
        return len(made)

    monkeypatch.setattr(main.cases, "create_case", fake_create)
    return made


# ---------------------------------------------------------------------- rating

def test_a_rating_is_recorded_once_and_shared(client, monkeypatch, sent, cases_made):
    serve(monkeypatch, summary())
    calls = []

    async def fake_rate(booking_id, role, rating, comment):
        calls.append((booking_id, role, rating, comment))
        return NOW

    monkeypatch.setattr(acks, "rate", fake_rate)
    r = client.post(f"/api/ack/{TOKEN}", json={"action": "rate", "rating": 5, "feedback": "Smooth ride"})
    assert r.status_code == 200 and r.json()["rated_at"]
    assert calls == [(7, "passenger", 5, "Smooth ride")]
    assert cases_made == [], "a good rating needs nobody"
    (event,) = sent
    assert event["event"] == "feedback" and event["rating"] == 5
    assert event["booking_id"] == "LBS-20261202-0001", "the chat's ID is the key in Dataverse and DynamoDB"


def test_a_low_rating_opens_a_case_for_a_person(client, monkeypatch, sent, cases_made):
    serve(monkeypatch, summary(role="driver"))
    monkeypatch.setattr(acks, "rate", lambda *a: _coro(NOW))
    client.post(f"/api/ack/{TOKEN}", json={"action": "rate", "rating": 2, "feedback": "Passenger 40 min late"})
    (case,) = cases_made
    assert case["light"] == "AMBER" and "2-star" in case["message"]
    assert case["open_key"] == "rating:7:driver"


def test_rating_opens_at_pickup_not_before(client, monkeypatch, sent):
    serve(monkeypatch, summary(pickup=NOW + timedelta(minutes=30)))
    r = client.post(f"/api/ack/{TOKEN}", json={"action": "rate", "rating": 4})
    assert r.status_code == 409 and sent == []


def test_a_rating_must_be_one_to_five(client, monkeypatch):
    serve(monkeypatch, summary())
    assert client.post(f"/api/ack/{TOKEN}", json={"action": "rate", "rating": 6}).status_code == 422
    assert client.post(f"/api/ack/{TOKEN}", json={"action": "rate"}).status_code == 422


def test_the_page_offers_rating_after_pickup_until_rated(client, monkeypatch):
    serve(monkeypatch, summary())
    view = client.get(f"/api/ack/{TOKEN}").json()
    assert view["can_rate"] is True and view["ack_closed"] is True
    serve(monkeypatch, summary(rated_at=NOW.strftime("%Y-%m-%dT%H:%M:%S")))
    assert client.get(f"/api/ack/{TOKEN}").json()["can_rate"] is False


# --------------------------------------------------------------- update my details

def test_details_validation():
    ok, problem = acks.validate_details("passenger", {"phone": "+65 9123 4567", "email": "a@b.sg",
                                                      "car_plate": "SMS2667J"})
    assert problem is None
    assert ok == {"customer_phone": "+65 9123 4567", "customer_email": "a@b.sg"}, "a passenger has no car plate"
    driver, _ = acks.validate_details("driver", {"car_plate": "sms 2667 j", "name": "Ravi"})
    assert driver == {"driver_plate": "SMS 2667 J", "driver_name": "Ravi"}
    assert acks.validate_details("passenger", {"email": "not-an-email"})[1]
    assert acks.validate_details("passenger", {"phone": "1234"})[1]
    assert acks.validate_details("passenger", {"name": "  "})[1], "the passenger's name cannot be emptied"


def test_each_link_changes_only_its_own_details(client, monkeypatch, sent):
    serve(monkeypatch, summary(role="driver", pickup=NOW + timedelta(hours=1)))
    written = {}

    async def fake_update(booking_id, role, changes):
        written.update(role=role, changes=changes)

    async def fake_get(booking_id, role):
        return {"name": "Ravi", "phone": "+65 8111 2222", "email": "r@x.sg", "car_plate": "SMS2667J"}

    monkeypatch.setattr(acks, "update_details", fake_update)
    monkeypatch.setattr(acks, "get_details", fake_get)
    r = client.post(f"/api/ack/{TOKEN}/details",
                    json={"car_plate": "SMS2667J", "pickup_note": "ignored for a driver"})
    assert r.status_code == 200
    assert written == {"role": "driver", "changes": {"driver_plate": "SMS2667J"}}
    assert sent[0]["event"] == "details" and sent[0]["role"] == "driver"


def test_details_close_two_hours_after_pickup(client, monkeypatch):
    serve(monkeypatch, summary(pickup=NOW - timedelta(hours=3)))
    assert client.get(f"/api/ack/{TOKEN}/details").status_code == 410


# --------------------------------------------------- shared acknowledgements: out

def test_payload_uses_the_chat_id_and_falls_back_to_the_reference():
    p = sync_out.payload(external_ref=None, reference="NL-X", role="driver", event="ack", at=NOW)
    assert p["booking_id"] == "NL-X" and p["source"] == "aws"
    assert p["at"] == NOW.strftime("%Y-%m-%dT%H:%M:%S")


def test_targets_come_from_the_settings(monkeypatch):
    monkeypatch.delenv("POWER_AUTOMATE_ACK_URL", raising=False)
    monkeypatch.delenv("CHAT_API_URL", raising=False)
    assert sync_out.targets() == []
    monkeypatch.setenv("POWER_AUTOMATE_ACK_URL", "https://pa.example/flow")
    monkeypatch.setenv("CHAT_API_URL", "https://api.example/")
    monkeypatch.setenv("CHAT_API_KEY", "k")
    names = {n: (u, h) for n, u, h in sync_out.targets()}
    assert names["power_automate"][0] == "https://pa.example/flow"
    assert names["dynamodb"] == ("https://api.example/ack-copy", {"x-api-key": "k"})


def test_an_event_from_power_automate_is_not_sent_back(monkeypatch):
    monkeypatch.setattr(sync_out, "targets", lambda: [("power_automate", "u1", {}), ("dynamodb", "u2", {})])
    posted = []
    monkeypatch.setattr(sync_out, "_post", lambda url, headers, body: posted.append(url) or 200)
    result = asyncio.run(sync_out.send({"booking_id": "LBS-1", "source": "power_automate"}))
    assert posted == ["u2"] and result == {"dynamodb": "ok"}


def test_a_broken_partner_never_raises(monkeypatch):
    monkeypatch.setattr(sync_out, "targets", lambda: [("power_automate", "u1", {})])

    def boom(*a):
        raise TimeoutError("slow flow")

    monkeypatch.setattr(sync_out, "_post", boom)
    assert asyncio.run(sync_out.send({"booking_id": "LBS-1"})) == {"power_automate": "error: TimeoutError"}


# ---------------------------------------------------- shared acknowledgements: in

def test_power_automate_acknowledgement_is_recorded_here(client, monkeypatch, sent):
    import main
    monkeypatch.setenv("INTAKE_TOKEN", "secret-token")

    async def fake_one(sql, args=()):
        return {"id": 7, "reference": "NL-ABC123", "external_ref": "LBS-1"}

    recorded = []

    async def fake_ack(booking_id, role, feedback=None):
        recorded.append(("ack", booking_id, role))
        return NOW

    async def fake_tokens(booking_id):
        return {"driver": "d" * 43, "passenger": "p" * 43}

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(acks, "acknowledge", fake_ack)
    monkeypatch.setattr(acks, "ensure_tokens", fake_tokens)

    body = {"booking_id": "LBS-1", "role": "passenger", "event": "ack"}
    assert client.post("/api/intake/acks", json=body).status_code == 401
    assert client.post("/api/intake/acks", json=body, headers={"X-Intake-Token": "wrong"}).status_code == 401
    r = client.post("/api/intake/acks", json=body, headers={"X-Intake-Token": "secret-token"})
    assert r.status_code == 200 and recorded == [("ack", 7, "passenger")]
    assert sent[0]["source"] == "power_automate", "so it goes to DynamoDB but not back to Power Automate"


async def _coro(value):
    return value


# ------------------------------------------------- "something is wrong" answers

@pytest.mark.parametrize("action, role, minutes, ok", [
    ("cancel", "passenger", -50, True),     # 50 min before pickup
    ("cancel", "driver", -50, False),       # only the passenger cancels
    ("unable", "driver", -50, True),
    ("cancel", "passenger", 5, False),      # after pickup: WhatsApp the office instead
    ("help", "passenger", -10, True),       # inside the arrival window
    ("help", "passenger", -40, False),      # before it opens (T-30)
    ("issue", "driver", 30, True),          # still open after pickup, until + 2 h
    ("issue", "passenger", -10, False),
])
def test_who_may_answer_what_and_when(action, role, minutes, ok):
    pickup = NOW - timedelta(minutes=minutes)
    assert (acks.response_allowed(action, role, pickup, NOW) is None) is ok


@pytest.fixture
def office(monkeypatch):
    """Cases made, office emails and driver emails, without a database or Gmail."""
    import main
    seen = {"cases": [], "red_emails": [], "driver_emails": []}

    async def fake_create(**kwargs):
        seen["cases"].append(kwargs)
        return len(seen["cases"])

    async def fake_get(case_id):
        return {"id": case_id, "light": "RED", **seen["cases"][case_id - 1]}

    async def fake_notify(case):
        seen["red_emails"].append(case["open_key"])

    async def fake_one(sql, args=()):
        return {"driver_email": "ravi@x.sg", "driver_name": "Ravi", "driver_phone": "+65 8111 2222",
                "status": "confirmed"}

    async def fake_respond(booking_id, role, action, note):
        seen.setdefault("responses", []).append((role, action, note))
        return NOW

    monkeypatch.setattr(main.cases, "create_case", fake_create)
    monkeypatch.setattr(main.cases, "get_case", fake_get)
    monkeypatch.setattr(main.notify, "notify_red", fake_notify)
    monkeypatch.setattr(main.notify, "config", lambda: ("office@x.sg", "pw", "owner@x.sg"))
    monkeypatch.setattr(main.notify, "_send", lambda u, p, m: seen["driver_emails"].append(m["To"]))
    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(acks, "respond", fake_respond)
    return seen


def test_a_passenger_cancel_alerts_the_office_and_the_driver(client, monkeypatch, sent, office):
    serve(monkeypatch, summary(pickup=NOW + timedelta(minutes=50)))
    r = client.post(f"/api/ack/{TOKEN}", json={"action": "cancel", "feedback": "Flight cancelled"})
    assert r.status_code == 200 and "cancellation" in r.json()["message"]
    assert office["responses"] == [("passenger", "cancel", "Flight cancelled")]
    (case,) = office["cases"]
    assert case["light"] == "RED" and case["open_key"] == "response:7:passenger:cancel"
    assert office["red_emails"] == ["response:7:passenger:cancel"]
    assert office["driver_emails"] == ["ravi@x.sg"], "the driver is told to hold"
    assert sent[0]["event"] == "cancel" and sent[0]["comment"] == "Flight cancelled"


def test_cant_find_driver_shows_the_drivers_number(client, monkeypatch, sent, office):
    serve(monkeypatch, summary(pickup=NOW + timedelta(minutes=10)))
    r = client.post(f"/api/ack/{TOKEN}", json={"action": "help"})
    assert r.status_code == 200 and "+65 8111 2222" in r.json()["message"]
    assert office["driver_emails"] == [], "only a cancel request emails the driver"


def test_a_driver_cannot_cancel_for_the_passenger(client, monkeypatch, sent, office):
    serve(monkeypatch, summary(role="driver", pickup=NOW + timedelta(minutes=50)))
    assert client.post(f"/api/ack/{TOKEN}", json={"action": "cancel"}).status_code == 409
    assert office["cases"] == [] and sent == []


def test_a_cancel_from_power_automate_opens_a_case_without_a_second_email(client, monkeypatch, sent, office):
    monkeypatch.setenv("INTAKE_TOKEN", "secret-token")

    async def fake_one(sql, args=()):
        return {"id": 7, "reference": "NL-ABC123", "external_ref": "LBS-1", "status": "confirmed"}

    import main
    monkeypatch.setattr(main.db, "fetch_one", fake_one)

    async def fake_tokens(booking_id):
        return {"driver": "d" * 43, "passenger": "p" * 43}

    monkeypatch.setattr(acks, "ensure_tokens", fake_tokens)
    body = {"booking_id": "LBS-1", "role": "passenger", "event": "cancel", "comment": "Changed plans"}
    r = client.post("/api/intake/acks", json=body, headers={"X-Intake-Token": "secret-token"})
    assert r.status_code == 200
    assert office["cases"][0]["open_key"] == "response:7:passenger:cancel"
    assert office["red_emails"] == [], "Power Automate has already emailed the office"
    wrong = {**body, "role": "driver"}
    assert client.post("/api/intake/acks", json=wrong, headers={"X-Intake-Token": "secret-token"}).status_code == 422


def test_after_a_cancel_request_nothing_more_is_chased():
    import checks
    b = {"status": "confirmed", "pickup_at": NOW + timedelta(minutes=40), "driver_name": "Ravi",
         "driver_acked_at": None, "passenger_acked_at": None, "driver_arrived_at": None,
         "passenger_arrived_at": None, "passenger_response": "cancel", "driver_response": None}
    assert checks.rules_for(b, NOW) == [] and checks.reminders_due(b, NOW) == []


def test_an_unable_driver_is_not_chased_but_the_passenger_still_is():
    import checks, reminders, whatsapp
    b = {"status": "confirmed", "pickup_at": NOW + timedelta(minutes=40), "driver_name": "Ravi",
         "driver_acked_at": None, "passenger_acked_at": NOW, "driver_arrived_at": None,
         "passenger_arrived_at": None, "passenger_response": None, "driver_response": "unable",
         "driver_email": "r@x.sg", "customer_email": "c@x.sg",
         "driver_phone": "+6581112222", "customer_phone": "+6591234567"}
    assert checks.rules_for(b, NOW) == [], "the unable case is the follow-up, not missing-ack"
    assert [r for r, _ in reminders.recipients_wanted(b, "arrival")] == ["passenger"]
    assert [r for r, _ in whatsapp.wanted(b, "arrival")] == ["passenger"]
    b["pickup_at"] = NOW
    assert checks.rules_for(b, NOW) == ["passenger-arrival"]
