"""7 Dec 2026: dispatch changes shared with Power Automate both ways (flows C and D)."""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import sync_out  # noqa: E402

ROW = {"id": 5, "reference": "NL-2UNCUN", "external_ref": "LBS-20261206204600-676",
       "status": "confirmed", "driver_name": "Darren", "driver_phone": "+65 9619 1711",
       "driver_email": "d@example.com", "driver_plate": "SND1234X",
       "pickup_at": datetime(2026, 12, 6, 22, 0), "test_booking": 1}


def test_payload_uses_the_lbs_id_and_dataverse_mobile():
    body = sync_out.booking_payload(ROW)
    assert body["booking_id"] == "LBS-20261206204600-676"
    assert body["driver_mobile"] == "6596191711" and body["driver_plate"] == "SND1234X"
    assert body["pickup_at"] == "2026-12-06T22:00:00" and body["status"] == "confirmed"
    assert body["source"] == "aws" and body["test_booking"] is True
    assert sync_out.booking_payload({**ROW, "external_ref": None})["booking_id"] == "NL-2UNCUN"


def test_sent_only_when_set_up_and_never_back_to_dataverse(monkeypatch):
    sent = []
    monkeypatch.setattr(sync_out, "_post", lambda url, h, body: sent.append((url, body)) or 200)
    monkeypatch.delenv("POWER_AUTOMATE_BOOKING_URL", raising=False)
    assert asyncio.run(sync_out.booking_changed(ROW)) == "skipped"
    monkeypatch.setenv("POWER_AUTOMATE_BOOKING_URL", "https://flow.example/c")
    assert asyncio.run(sync_out.booking_changed(ROW, "dataverse")) == "skipped"
    assert asyncio.run(sync_out.booking_changed(ROW)) == "ok"
    assert sent[0][0] == "https://flow.example/c"


@pytest.fixture
def intake(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    calls = []

    async def fetch_one(sql, args=()):
        return {"id": 5} if args and args[0] in ("LBS-1", "NL-ABC") else None

    async def update(booking_id, body, request, source):
        calls.append((booking_id, body.model_dump(exclude_unset=True), source))
        return {"ok": True}

    monkeypatch.setenv("INTAKE_TOKEN", "tok")
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(main.db, "fetch_one", fetch_one)
    monkeypatch.setattr(main, "_update_booking", update)
    return TestClient(main.app), calls


def test_power_app_change_applied_as_a_board_save(intake):
    client, calls = intake
    r = client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tok"},
                    json={"booking_id": "LBS-1", "status": "confirmed", "driver_name": "Ah Seng",
                          "driver_phone": "6591234567", "driver_plate": "SLA88K"})
    assert r.status_code == 200
    booking_id, changes, source = calls[0]
    assert booking_id == 5 and source == "dataverse"
    assert changes["driver_phone"] == "+6591234567" and changes["driver_plate"] == "SLA88K"
    assert "booking_id" not in changes


def test_intake_needs_the_token_and_a_known_booking(intake):
    client, calls = intake
    assert client.post("/api/intake/booking-update", json={"booking_id": "LBS-1"}).status_code == 401
    assert client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tok"},
                       json={"booking_id": "LBS-9"}).status_code == 404
    assert client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tok"},
                       json={"booking_id": "LBS-1", "status": "flying"}).status_code == 200


def test_board_route_has_no_source_parameter():
    import inspect
    import main
    assert "source" not in inspect.signature(main.admin_update_booking).parameters


def test_one_flow_address_takes_every_kind(monkeypatch):
    sent = []
    monkeypatch.setattr(sync_out, "_post", lambda url, h, body: sent.append((url, body["kind"])) or 200)
    for k in ("POWER_AUTOMATE_ACK_URL", "POWER_AUTOMATE_BOOKING_URL", "POWER_AUTOMATE_DRIVER_URL",
              "CHAT_API_URL", "CHAT_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("POWER_AUTOMATE_URL", "https://flow.example/one")
    asyncio.run(sync_out.booking_changed(ROW))
    asyncio.run(sync_out.driver_changed({"phone": "+6591234567", "name": "Ah Seng"}))
    asyncio.run(sync_out.send(sync_out.payload(external_ref="LBS-1", reference="NL-A", role="driver",
                                               event="ack", at=None)))
    assert sent == [("https://flow.example/one", "booking"), ("https://flow.example/one", "driver"),
                    ("https://flow.example/one", "ack")]
    monkeypatch.setenv("POWER_AUTOMATE_BOOKING_URL", "https://flow.example/c")
    assert sync_out.power_automate_url("POWER_AUTOMATE_BOOKING_URL") == "https://flow.example/c"


def test_dataverse_words_are_understood(intake):
    client, calls = intake
    for word, want in (("Pending Confirmation", "pending"), ("In Progress", "in_progress"),
                       ("Confirmed", "confirmed"), ("Cancelled", "cancelled")):
        client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tok"},
                    json={"booking_id": "LBS-1", "status": word})
        assert calls[-1][1]["status"] == want
    r = client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tok"},
                    json={"booking_id": "LBS-1", "status": "", "driver_name": "Ah Seng"})
    assert r.status_code == 200 and "status" not in calls[-1][1]


def test_token_with_a_wrapped_line_is_accepted(intake):
    client, calls = intake
    r = client.post("/api/intake/booking-update", headers={"X-Intake-Token": " t o\tk "},
                    json={"booking_id": "LBS-1", "driver_name": "Ah Seng"})
    assert r.status_code == 200
    assert client.post("/api/intake/booking-update", headers={"X-Intake-Token": "tokx"},
                       json={"booking_id": "LBS-1"}).status_code == 401


def test_dataverse_status_only_moves_forward():
    """8 Dec 2026: a late "Pending Confirmation" echo after Confirm no longer undoes it."""
    import main
    assert not main._status_moves_forward("confirmed", "pending")
    assert not main._status_moves_forward("in_progress", "confirmed")
    assert not main._status_moves_forward("in_progress", "in_progress")
    assert main._status_moves_forward("pending", "confirmed")
    assert main._status_moves_forward("confirmed", "completed")
    assert main._status_moves_forward("in_progress", "cancelled")
    assert not main._status_moves_forward("cancelled", "cancelled")
