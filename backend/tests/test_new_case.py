"""The "New case" form's endpoint: which origins it accepts, and that it triages like
everything else does.

The point of the origin whitelist is provenance: a hand-logged case must never be
indistinguishable from a triaged chat message or a check result.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import cases  # noqa: E402
import jev  # noqa: E402

CASE_ROW = {
    "id": 11, "origin": "whatsapp", "contact": "+65 9123 4001",
    "message": "customer says the driver is late", "booking_reference": None,
    "conversation_id": None, "intent": "complaint", "urgency": 4.0, "mood": 2.0,
    "send_now": 0.05, "light": "RED", "reason": "staff now: urgency 4.0 >= 3.5",
    "status": "new", "resolved_at": None, "created_at": "2026-11-25T09:00:00",
    "updated_at": "2026-11-25T09:00:00",
}


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    return TestClient(main.app), monkeypatch


@pytest.fixture
def store(monkeypatch):
    made = []

    async def fake_create(**kwargs):
        made.append(kwargs)
        return 11

    async def fake_get(case_id):
        return {**CASE_ROW, **{k: v for k, v in made[0].items() if v is not None}}

    monkeypatch.setattr(cases, "create_case", fake_create)
    monkeypatch.setattr(cases, "get_case", fake_get)
    return made


def answers(intent="complaint", urgency=4.0, mood=2.0, send_now=0.05):
    return {
        "intent": jev.Answer(intent, 0.9, {"complaint": 0.9}),
        "urgency": jev.Answer(urgency, 0.9),
        "mood": jev.Answer(mood, 0.9),
        "send_now": jev.Answer(send_now, None),
    }


# ------------------------------------------------------------------- accepting

@pytest.mark.parametrize("origin", ["whatsapp", "email", "phone"])
def test_each_manual_origin_is_accepted_and_triaged(client, store, monkeypatch, origin):
    c, _ = client
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers())

    r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
               json={"origin": origin, "contact": "+65 9123 4001", "message": "driver is late"})
    assert r.status_code == 201
    (made,) = store
    assert made["origin"] == origin
    assert made["light"] == "RED"
    assert made["contact"] == "+65 9123 4001"


@pytest.mark.parametrize("origin", ["chat", "ack", "check"])
def test_a_form_cannot_claim_a_system_origin(origin):
    from fastapi.testclient import TestClient
    import main

    with pytest.raises(Exception):
        # Pydantic rejects it at the model boundary.
        main.NewCaseIn(origin=origin, contact="x", message="y")


def test_system_origins_are_a_422_over_http(client, store):
    c, _ = client
    for origin in ("chat", "ack", "check"):
        r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
                   json={"origin": origin, "contact": "x", "message": "y"})
        assert r.status_code == 422, origin
    assert store == []


def test_an_unknown_origin_is_a_422(client, store):
    c, _ = client
    r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
               json={"origin": "sms", "contact": "x", "message": "y"})
    assert r.status_code == 422


def test_missing_fields_are_rejected(client, store):
    c, _ = client
    for body in ({"origin": "phone", "message": "y"},
                 {"origin": "phone", "contact": "x"},
                 {"origin": "phone", "contact": "", "message": "y"}):
        r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"}, json=body)
        assert r.status_code == 422, body


def test_a_long_message_is_accepted(client, store, monkeypatch):
    c, _ = client
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers())
    r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
               json={"origin": "email", "contact": "a@b.sg", "message": "x" * 2000})
    assert r.status_code == 201


# ------------------------------------------------------- unavailable triage

def test_an_unavailable_triage_still_saves_an_amber_case(client, store, monkeypatch):
    """The form (unlike chat) is a person asking for it: save the fallback."""
    c, _ = client
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
               json={"origin": "phone", "contact": "+65 9123 4001", "message": "something odd"})
    assert r.status_code == 201
    (made,) = store
    assert made["light"] == "AMBER"
    assert made["reason"] == "triage unavailable"
    assert made["intent"] is None


def test_a_failing_jev_call_still_saves(client, store, monkeypatch):
    c, _ = client
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")

    def boom(*a, **k):
        raise jev.JevError("down")

    monkeypatch.setattr(jev, "ask_jev", boom)
    r = c.post("/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
               json={"origin": "email", "contact": "a@b.sg", "message": "x"})
    assert r.status_code == 201
    assert store[0]["reason"] == "triage unavailable"


def test_the_endpoint_needs_the_passcode(client):
    c, _ = client
    assert c.post("/api/admin/cases", json={
        "origin": "phone", "contact": "x", "message": "y",
    }).status_code == 401