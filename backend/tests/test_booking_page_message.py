"""6 Dec 2026: 'Need help with this trip?' on the booking page. Stubbed database, Jev and crew."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import acks  # noqa: E402
import cases  # noqa: E402
import triage  # noqa: E402

NOW = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
TOKEN = "T" * 43


def summary(role="passenger", pickup=NOW + timedelta(days=2)):
    return {"booking_id": 7, "reference": "NL-ABC123", "pickup_at": pickup, "status": "confirmed",
            "role": role}


@pytest.fixture
def wired(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    made, drafts, emails, crew = [], [], [], []
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(acks, "now", lambda: NOW)

    async def no_refusal(token):
        return None

    async def resolve(token):
        return dict(state["summary"])

    async def details(booking_id, role):
        return {"phone": "+65 9123 4567", "email": "p@example.com"}

    async def create(**kw):
        made.append(kw)
        return len(made)

    async def get_case(case_id):
        return {"id": case_id, **made[case_id - 1]}

    async def notify_red(case):
        emails.append(case)

    async def set_draft(case_id, st, reply=None, note=None):
        drafts.append((case_id, st, reply))

    async def recent(ref, role, since):
        return state["recent"]

    async def crew_draft(case_id, message):
        crew.append((case_id, message))

    state = {"summary": summary(), "recent": 0}
    monkeypatch.setattr(main, "_ack_refusal", no_refusal)
    monkeypatch.setattr(acks, "resolve", resolve)
    monkeypatch.setattr(acks, "get_details", details)
    monkeypatch.setattr(cases, "create_case", create)
    monkeypatch.setattr(cases, "get_case", get_case)
    monkeypatch.setattr(cases, "set_draft", set_draft)
    monkeypatch.setattr(cases, "recent_messages", recent)
    monkeypatch.setattr(main.notify, "notify_red", notify_red)
    monkeypatch.setattr(main, "_crew_draft", crew_draft)
    monkeypatch.setattr(triage, "triage", lambda text, timeout=None: triage.Triage(
        light="AMBER", reason="change request", available=True, intent="change", urgency=0.3))
    return TestClient(main.app), state, made, drafts, emails, crew


def test_message_becomes_a_case_and_a_crew_draft(wired):
    client, state, made, drafts, emails, crew = wired
    r = client.post(f"/api/ack/{TOKEN}/message", json={"text": "Can we leave 30 min later?"})
    assert r.status_code == 200 and r.json()["urgent"] is False
    assert made[0]["light"] == "AMBER" and made[0]["origin"] == "ack"
    assert made[0]["contact"] == "+65 9123 4567" and made[0]["booking_reference"] == "NL-ABC123"
    assert emails == []
    assert drafts == [(1, "pending", None)]
    assert crew[0][1].startswith("Booking NL-ABC123. My phone number is +65 9123 4567.")


def test_urgent_button_is_red_and_emails_the_office(wired):
    client, state, made, drafts, emails, crew = wired
    r = client.post(f"/api/ack/{TOKEN}/message", json={"urgent": True})
    assert r.status_code == 200 and r.json()["urgent"] is True
    assert made[0]["light"] == "RED" and "my driver is not here" in made[0]["message"]
    assert len(emails) == 1


def test_driver_message_has_no_customer_draft(wired):
    client, state, made, drafts, emails, crew = wired
    state["summary"] = summary(role="driver")
    client.post(f"/api/ack/{TOKEN}/message", json={"text": "Stuck in traffic"})
    assert made and crew == [] and drafts == []


def test_empty_message_and_spam_brake(wired):
    client, state, made, drafts, emails, crew = wired
    assert client.post(f"/api/ack/{TOKEN}/message", json={"text": " "}).status_code == 422
    state["recent"] = 5
    assert client.post(f"/api/ack/{TOKEN}/message", json={"text": "hello again"}).status_code == 429


def test_closed_link_refuses(wired):
    client, state, made, drafts, emails, crew = wired
    state["summary"] = summary(pickup=NOW - timedelta(days=30))
    assert client.post(f"/api/ack/{TOKEN}/message", json={"text": "hi there"}).status_code == 410


def test_crew_draft_saved(monkeypatch):
    import asyncio
    import main

    saved = []

    async def set_draft(case_id, st, reply=None, note=None):
        saved.append((st, reply, note))

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"outcome": "pass", "reply": "Hello, done."}

    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json, headers):
            assert headers["X-Crew-Token"] == "crew-test"
            return Resp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setattr(cases, "set_draft", set_draft)
    monkeypatch.setenv("CREW_LOOKUP_TOKEN", "crew-test")
    asyncio.run(main._crew_draft(3, "msg"))
    assert saved == [("ready", "Hello, done.", None)]
