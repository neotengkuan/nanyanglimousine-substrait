"""The driver's email on a booking: staff-only, like the driver's phone.

It feeds the reminders, so it must be editable from the dispatch board — and it must not
leak to a customer, whose tracking view is authenticated by a reference alone.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

ROW = {
    "id": 7, "reference": "NL-ABC123", "customer_name": "Amelia Tan",
    "customer_email": "amelia@example.com", "customer_phone": "+65 9123 4001",
    "vehicle_key": "toyota_alphard_vellfire", "service_type": "point_to_point",
    "hours": 0, "pickup_at": "2026-11-25T18:30:00", "pickup_location": "Marina Bay Sands",
    "dropoff_location": "Raffles Hotel", "passengers": 2, "large_luggage": 0,
    "small_luggage": 0, "flight_number": None, "cross_border": 0, "meet_and_greet": 0,
    "infant_seat": 0, "booster_seat": 0, "bicycle_rack": 0, "card_payment": 0,
    "notes": None, "status": "confirmed", "quoted_total_cents": 8500, "currency": "SGD",
    "driver_name": "Ravi Kumar", "driver_phone": "+65 9123 4567",
    "driver_email": "ravi@example.com", "admin_notes": "internal only",
    "created_at": "2026-11-25T09:00:00",
}


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    return TestClient(main.app), monkeypatch, main


def test_the_admin_patch_stores_and_clears_the_driver_email(client):
    c, monkeypatch, main = client
    executed = []

    async def fake_one(sql, args=()):
        return ROW

    async def fake_exec(sql, args=()):
        executed.append((" ".join(sql.split()), args))
        return 1

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(main.db, "execute", fake_exec)
    headers = {"X-Admin-Passcode": "pw"}

    c.patch("/api/admin/bookings/7", json={"driver_email": "ravi@example.com"}, headers=headers)
    assert any("driver_email = %s" in sql for sql, _ in executed)

    c.patch("/api/admin/bookings/7", json={"driver_email": ""}, headers=headers)
    cleared = [args for sql, args in executed if "driver_email = %s" in sql]
    assert cleared[-1][0] is None, "an empty value clears it rather than storing ''"


def test_the_admin_list_shows_the_driver_email(client):
    c, monkeypatch, main = client

    async def fake_all(sql, args=()):
        return [ROW]

    monkeypatch.setattr(main.db, "fetch_all", fake_all)
    body = c.get("/api/admin/bookings", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["bookings"][0]["driver_email"] == "ravi@example.com"


def test_the_public_tracking_view_never_shows_it(client):
    """A reference is the only credential there; staff contact details stay out."""
    c, monkeypatch, main = client

    async def fake_one(sql, args=()):
        return ROW

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    body = c.get("/api/bookings/NL-ABC123").json()
    assert "driver_email" not in body
    assert "driver_phone" not in body
    assert "ravi@example.com" not in str(body)