"""The admin case-queue endpoints: access, filters, status changes.

Same approach as the existing admin tests — the database is stubbed at `main.db` /
`cases.db`, so what is under test is the route's contract, not SQL.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")


CASE = {
    "id": 1, "origin": "chat", "contact": "+65 9123 4001",
    "message": "My flight landed and the driver isn't here!",
    "booking_reference": None, "conversation_id": "c-1", "intent": "driver_status",
    "urgency": 4.0, "mood": 1.0, "send_now": 0.05, "light": "RED",
    "reason": "staff now: urgency 4.0 >= 3.5", "status": "new", "resolved_at": None,
    "created_at": "2026-11-25T09:00:00", "updated_at": "2026-11-25T09:00:00",
}


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    return TestClient(main.app)


def _auth():
    return {"X-Admin-Passcode": "pw"}


# ------------------------------------------------------------------------- access

def test_cases_need_the_passcode(client):
    assert client.get("/api/admin/cases").status_code == 401
    assert client.get("/api/admin/cases", headers={"X-Admin-Passcode": "nope"}).status_code == 401
    assert client.patch("/api/admin/cases/1", json={"status": "resolved"}).status_code == 401


def test_cases_report_an_unconfigured_passcode(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    assert TestClient(main.app).get("/api/admin/cases").status_code == 503


def test_cases_need_the_database(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: False)
    assert TestClient(main.app).get("/api/admin/cases", headers=_auth()).status_code == 503


# ------------------------------------------------------------------------- list

def test_list_returns_cases_and_says_whether_triage_is_configured(client, monkeypatch):
    import cases

    async def fake_list(status=None):
        return [CASE]

    monkeypatch.setattr(cases, "list_cases", fake_list)
    body = client.get("/api/admin/cases", headers=_auth()).json()
    assert body["cases"][0]["light"] == "RED"
    assert body["triage_configured"] is False, "no TYPESAFE_API_KEY in this environment"
    assert body["triage_key_length"] == 0
    assert body["last_check"] is None


def test_the_key_is_reported_as_present_and_its_length_only(client, monkeypatch):
    """Diagnostics without disclosure: staff can tell the key reached the container and
    that it is not truncated, but the value never crosses the wire."""
    import cases

    async def fake_list(status=None):
        return []

    monkeypatch.setattr(cases, "list_cases", fake_list)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k" * 43)

    body = client.get("/api/admin/cases", headers=_auth()).json()
    assert body["triage_configured"] is True
    assert body["triage_key_length"] == 43
    assert "k" * 43 not in client.get("/api/admin/cases", headers=_auth()).text


def test_the_key_length_is_not_on_an_unauthenticated_route(client):
    """The queue response is passcode-gated; nothing here may leak to a stranger."""
    r = client.get("/api/admin/cases")
    assert r.status_code == 401
    assert "triage_key_length" not in r.text


def test_list_passes_the_tab_through(client, monkeypatch):
    import cases

    seen = {}

    async def fake_list(status=None):
        seen["status"] = status
        return []

    monkeypatch.setattr(cases, "list_cases", fake_list)
    client.get("/api/admin/cases?status=resolved", headers=_auth())
    assert seen["status"] == "resolved"


def test_unknown_tab_is_rejected(client, monkeypatch):
    import cases

    async def fake_list(status=None):
        raise ValueError(f"unknown status filter '{status}'")

    monkeypatch.setattr(cases, "list_cases", fake_list)
    r = client.get("/api/admin/cases?status=archived", headers=_auth())
    assert r.status_code == 422


# ------------------------------------------------------------------------ update

def test_status_change_returns_the_updated_case(client, monkeypatch):
    import cases

    async def fake_set(case_id, status):
        return {**CASE, "id": case_id, "status": status,
                "resolved_at": "2026-11-25T10:00:00" if status == "resolved" else None}

    monkeypatch.setattr(cases, "set_status", fake_set)
    body = client.patch("/api/admin/cases/1", json={"status": "resolved"}, headers=_auth()).json()
    assert body["status"] == "resolved"
    assert body["resolved_at"] == "2026-11-25T10:00:00"


def test_unknown_status_is_rejected_before_touching_the_table(client, monkeypatch):
    import cases

    called = {"n": 0}

    async def fake_set(case_id, status):
        called["n"] += 1
        return CASE

    monkeypatch.setattr(cases, "set_status", fake_set)
    r = client.patch("/api/admin/cases/1", json={"status": "done"}, headers=_auth())
    assert r.status_code == 422
    assert called["n"] == 0


def test_missing_case_is_a_404(client, monkeypatch):
    import cases

    async def fake_set(case_id, status):
        return None

    monkeypatch.setattr(cases, "set_status", fake_set)
    assert client.patch("/api/admin/cases/999", json={"status": "resolved"},
                        headers=_auth()).status_code == 404