"""Reassigning a driver: the old link dies, the new one works, and the page names the driver.

The failure this guards against is not "a link stops working" — it is the old driver
keeping a working credential for a trip that is no longer theirs, and being able to press
"I've arrived" from the kerb while the new driver is still on the way.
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

# Relative to the moment the test runs, not a fixed date: a hard-coded pickup stops being
# "in the future" within hours, and the link-expiry rule then turns every assertion into a
# 410. These tests are about the page, not about today's date.
#
# In the *service* timezone, not the container's. The app compares a pickup against UTC+8
# wall-clock; a fixture built from `datetime.now()` on a UTC box is eight hours behind and
# every "future" pickup reads as long past.
NOW = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
PICKUP = NOW + timedelta(hours=1)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows           # statements (sql, args) in order
        self.existing = {"token": "OLD" * 14 + "X"}   # a 43-char token already minted
        self.lastrowid = 1

    async def execute(self, sql, args=()):
        self.rows.append((" ".join(sql.split()), args))
        return 1

    async def fetchone(self):
        # The row for the SELECT comes from `existing`, set by the test. Any other read
        # returns None, as an empty table would.
        return self.existing


class FakePool:
    def __init__(self, cur):
        self.cur = cur

    def __call__(self):
        cur = self.cur

        class Ctx:
            async def __aenter__(self):
                return cur

            async def __aexit__(self, *exc):
                return False

        return Ctx()


@pytest.fixture
def cur(monkeypatch):
    statements = []
    cursor = FakeCursor(statements)

    # The existing token is read first, then moved, then replaced.
    monkeypatch.setattr(acks.db, "cursor", FakePool(cursor))
    return statements, cursor


@pytest.mark.asyncio
async def test_the_old_token_is_voided_and_a_new_one_issued(cur):
    statements, cursor = cur
    await acks.reassign_driver(7, "Ravi Kumar")

    sqls = [sql for sql, _ in statements]
    assert any(s.startswith("SELECT token FROM booking_acknowledgements") for s in sqls)
    assert any("INSERT INTO voided_ack_tokens" in s for s in sqls)
    assert any(s.startswith("UPDATE booking_acknowledgements") for s in sqls)


@pytest.mark.asyncio
async def test_the_void_keeps_who_held_it(cur):
    statements, _ = cur
    await acks.reassign_driver(7, "Ravi Kumar")
    (_insert, args) = next((s, a) for s, a in statements if "voided_ack_tokens" in s)
    assert "Ravi Kumar" in args, "the record should say which driver's link this was"


@pytest.mark.asyncio
async def test_the_new_driver_starts_with_a_clean_sheet(cur):
    """The previous driver's acknowledgement and arrival must not carry over."""
    statements, _ = cur
    await acks.reassign_driver(7, "Ravi Kumar")
    sql = next(s for s, _ in statements if s.startswith("UPDATE booking_acknowledgements"))
    assert "acknowledged_at = NULL" in sql
    assert "arrived_at = NULL" in sql, (
        "carrying this over would tell the office the new driver had arrived"
    )
    assert "token = %s" in sql


@pytest.mark.asyncio
async def test_a_first_assignment_with_no_previous_token_still_works(cur):
    """A booking that never had a link minted: there is nothing to void, but it must not
    crash, and the new token still gets created."""
    statements, cursor = cur
    cursor.existing = None           # no row yet: nothing to void
    await acks.reassign_driver(7, None)
    assert not any("voided_ack_tokens" in s for s, _ in statements)
    assert any(s.startswith("UPDATE booking_acknowledgements") for s, _ in statements)


# ------------------------------------------------------------- voided lookups

@pytest.mark.asyncio
async def test_a_voided_token_reports_its_reason(monkeypatch):
    async def fake_one(sql, args=()):
        return {"reason": "reassigned"} if args[0] == "old" else None

    monkeypatch.setattr(acks.db, "fetch_one", fake_one)
    assert await acks.voided_reason("old") == "reassigned"
    assert await acks.voided_reason("never-seen") is None


@pytest.mark.asyncio
async def test_an_empty_token_is_not_looked_up(monkeypatch):
    called = {"n": 0}

    async def fake_one(sql, args=()):
        called["n"] += 1
        return None

    monkeypatch.setattr(acks.db, "fetch_one", fake_one)
    assert await acks.voided_reason("") is None
    assert called["n"] == 0


# ------------------------------------------------------------------- the page

@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    return TestClient(main.app)


def summary(role="driver", driver_name="New Driver"):
    return {
        "booking_id": 7, "reference": "NL-ABC123", "service_type": "point_to_point",
        "vehicle_key": "toyota_alphard_vellfire", "pickup_at": PICKUP,
        "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
        "passengers": 2, "flight_number": None, "status": "confirmed",
        "role": role, "acknowledged_at": None, "arrived_at": None,
        "feedback_light": None, "driver_name": driver_name,
    }


def test_the_page_names_the_assigned_driver(client, monkeypatch):
    async def fake_resolve(token):
        return summary(driver_name="Alice Chua")

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "resolve", fake_resolve)
    monkeypatch.setattr(acks, "voided_reason", not_voided)
    body = client.get("/api/ack/" + "T" * 43).json()
    assert body["driver_name"] == "Alice Chua"


def test_an_old_driver_link_says_the_trip_was_reassigned(client, monkeypatch):
    async def fake_resolve(token):
        return summary()

    async def reassigned(token):
        return "reassigned"

    monkeypatch.setattr(acks, "resolve", fake_resolve)
    monkeypatch.setattr(acks, "voided_reason", reassigned)

    r = client.get("/api/ack/" + "T" * 43)
    assert r.status_code == 410
    assert r.json()["detail"] == "This trip has been reassigned."


def test_an_old_driver_link_cannot_acknowledge_or_arrive(client, monkeypatch):
    async def fake_resolve(token):
        return summary()

    async def reassigned(token):
        return "reassigned"

    async def no_calls(*a, **k):
        raise AssertionError("a voided link must not write anything")

    monkeypatch.setattr(acks, "resolve", fake_resolve)
    monkeypatch.setattr(acks, "voided_reason", reassigned)
    monkeypatch.setattr(acks, "acknowledge", no_calls)
    monkeypatch.setattr(acks, "arrive", no_calls)

    for action in ("acknowledge", "arrive"):
        r = client.post("/api/ack/" + "T" * 43, json={"action": action})
        assert r.status_code == 410, action
        assert "reassigned" in r.json()["detail"]


def test_an_ordinary_unknown_link_is_not_called_a_reassignment(client, monkeypatch):
    async def no_booking(token):
        return None

    async def not_voided(token):
        return None

    monkeypatch.setattr(acks, "resolve", no_booking)
    monkeypatch.setattr(acks, "voided_reason", not_voided)
    r = client.get("/api/ack/" + "x" * 43)
    assert r.status_code == 404
    assert "not valid" in r.json()["detail"]


# ------------------------------------------------------- the board actually does it

def test_changing_the_driver_reassigns(monkeypatch):
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    calls = []

    async def fake_one(sql, args=()):
        if sql.strip().startswith("SELECT id, driver_name"):
            return {"id": 7, "driver_name": "Ravi Kumar"}
        return {"id": 7, "reference": "NL-ABC123", "customer_name": "a",
                "customer_email": None, "customer_phone": "b", "vehicle_key": "mercedes_v_series",
                "service_type": "point_to_point", "hours": 0, "pickup_at": "2026-11-25T18:00:00",
                "pickup_location": "x", "dropoff_location": None, "passengers": 1,
                "large_luggage": 0, "small_luggage": 0, "flight_number": None,
                "cross_border": 0, "meet_and_greet": 0, "infant_seat": 0, "booster_seat": 0,
                "bicycle_rack": 0, "card_payment": 0, "notes": None, "status": "confirmed",
                "quoted_total_cents": 8500, "currency": "SGD", "driver_name": "Alice Chua",
                "driver_phone": None, "driver_email": None, "admin_notes": None,
                "created_at": "2026-11-25T09:00:00"}

    async def fake_exec(sql, args=()):
        return 1

    async def fake_reassign(booking_id, previous):
        calls.append((booking_id, previous))

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(main.db, "execute", fake_exec)
    monkeypatch.setattr(main.acks, "reassign_driver", fake_reassign)

    from fastapi.testclient import TestClient
    TestClient(main.app).patch("/api/admin/bookings/7",
                               json={"driver_name": "Alice Chua"},
                               headers={"X-Admin-Passcode": "pw"})
    assert calls == [(7, "Ravi Kumar")], "the previous driver is recorded on the void"


def test_saving_the_same_driver_does_not_rotate_the_link(monkeypatch):
    """Staff re-saving the form must not invalidate a link that was already sent."""
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    calls = []

    async def fake_one(sql, args=()):
        if sql.strip().startswith("SELECT id, driver_name"):
            return {"id": 7, "driver_name": "Ravi Kumar"}
        return BOOKING_ROW

    async def fake_reassign(*a):
        calls.append(a)

    monkeypatch.setattr(main.db, "fetch_one", fake_one)
    monkeypatch.setattr(main.db, "execute", lambda *a, **k: _coro(1))
    monkeypatch.setattr(main.acks, "reassign_driver", fake_reassign)

    from fastapi.testclient import TestClient
    r = TestClient(main.app).patch("/api/admin/bookings/7",
                                   json={"driver_name": " Ravi Kumar "},
                                   headers={"X-Admin-Passcode": "pw"})
    assert r.status_code == 200, r.text
    assert calls == [], "same name (even with spaces) is not a reassignment"


async def _coro(v):
    return v

BOOKING_ROW = {
    "id": 7, "reference": "NL-ABC123", "customer_name": "a", "customer_email": None,
    "customer_phone": "b", "vehicle_key": "mercedes_v_series",
    "service_type": "point_to_point", "hours": 0, "pickup_at": "2026-11-25T18:00:00",
    "pickup_location": "x", "dropoff_location": None, "passengers": 1,
    "large_luggage": 0, "small_luggage": 0, "flight_number": None, "cross_border": 0,
    "meet_and_greet": 0, "infant_seat": 0, "booster_seat": 0, "bicycle_rack": 0,
    "card_payment": 0, "notes": None, "status": "confirmed", "quoted_total_cents": 8500,
    "currency": "SGD", "driver_name": "Ravi Kumar", "driver_phone": None,
    "driver_email": None, "admin_notes": None, "created_at": "2026-11-25T09:00:00",
}
