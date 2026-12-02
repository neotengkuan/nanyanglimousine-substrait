"""Acknowledgement records: tokens, the two timestamps, and the time windows.

The database is stubbed, so what is under test is the logic that has been wrong before or
that is easy to get wrong: replay behaviour, the arrival gate, and expiry arithmetic.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import acks  # noqa: E402

PICKUP = datetime(2026, 11, 25, 18, 0)


# ---------------------------------------------------------------------- tokens

def test_a_token_is_long_and_random():
    a, b = acks.new_token(), acks.new_token()
    assert len(a) >= 43, "32 bytes of base64url"
    assert a != b
    assert all(c.isalnum() or c in "-_" for c in a), "URL-safe, no escaping needed"


@pytest.mark.asyncio
async def test_minting_is_idempotent_and_returns_both_roles(monkeypatch):
    executed = []
    rows = [
        {"role": "driver", "token": "D" * 43},
        {"role": "passenger", "token": "P" * 43},
    ]

    async def fake_exec(sql, args=()):
        executed.append(" ".join(sql.split()))
        return 0

    async def fake_all(sql, args=()):
        return rows

    monkeypatch.setattr(acks.db, "execute", fake_exec)
    monkeypatch.setattr(acks.db, "fetch_all", fake_all)

    first = await acks.ensure_tokens(7)
    second = await acks.ensure_tokens(7)

    assert first == second == {"driver": "D" * 43, "passenger": "P" * 43}
    assert first["driver"] != first["passenger"], "one leaked link must not open both"
    assert all("ON DUPLICATE KEY UPDATE id = id" in sql for sql in executed), (
        "a second mint must not overwrite the first token"
    )


# ------------------------------------------------------------------- time windows

@pytest.mark.parametrize(
    "minutes_after_pickup, expired",
    [(-200, False), (0, False), (119, False), (120, False), (121, True), (600, True)],
)
def test_a_link_lives_until_two_hours_after_pickup(minutes_after_pickup, expired):
    at = PICKUP + timedelta(minutes=minutes_after_pickup)
    assert acks.is_expired(PICKUP, at) is expired


@pytest.mark.parametrize(
    "minutes_from_pickup, opens",
    [(-31, False), (-30, True), (-15, True), (0, True), (119, True), (121, False)],
)
def test_arrival_opens_half_an_hour_before_pickup(minutes_from_pickup, opens):
    at = PICKUP + timedelta(minutes=minutes_from_pickup)
    assert acks.arrival_open(PICKUP, at) is opens


# ------------------------------------------------------------ recording a fact

@pytest.mark.asyncio
async def test_acknowledging_keeps_the_first_time(monkeypatch):
    """A double tap must not move the time the acknowledgement was made."""
    first = datetime(2026, 11, 25, 17, 0)
    stored = {"acknowledged_at": first, "arrived_at": None}

    async def fake_exec(sql, args=()):
        # Model MySQL: the WHERE ... IS NULL matches nothing the second time.
        if stored["acknowledged_at"] is None:
            stored["acknowledged_at"] = args[0]
        return 1

    async def fake_one(sql, args=()):
        return dict(stored)

    monkeypatch.setattr(acks.db, "execute", fake_exec)
    monkeypatch.setattr(acks.db, "fetch_one", fake_one)

    at = await acks.acknowledge(7, "driver")
    assert at == first


@pytest.mark.asyncio
async def test_a_replay_does_not_move_the_acknowledgement_time(monkeypatch):
    first = datetime(2026, 11, 25, 17, 0)
    later = datetime(2026, 11, 25, 17, 30)
    stored = {"acknowledged_at": first, "arrived_at": None}
    times = iter([first, later])

    async def fake_exec(sql, args=()):
        if stored["acknowledged_at"] is None:
            stored["acknowledged_at"] = args[0]
        return 1

    async def fake_one(sql, args=()):
        return dict(stored)

    monkeypatch.setattr(acks.db, "execute", fake_exec)
    monkeypatch.setattr(acks.db, "fetch_one", fake_one)
    monkeypatch.setattr(acks, "now", lambda: next(times))

    assert await acks.acknowledge(7, "driver") == first
    assert await acks.acknowledge(7, "driver") == first, "the replay reports the original time"


@pytest.mark.asyncio
async def test_arrival_stamps_its_own_column_not_the_acknowledgement(monkeypatch):
    """The two facts stay independent: arriving is not acknowledging."""
    executed = []
    row = {"acknowledged_at": None, "arrived_at": None}

    async def fake_exec(sql, args=()):
        executed.append(" ".join(sql.split()))
        row["arrived_at"] = args[0]
        return 1

    async def fake_one(sql, args=()):
        return dict(row)

    monkeypatch.setattr(acks.db, "execute", fake_exec)
    monkeypatch.setattr(acks.db, "fetch_one", fake_one)

    arrived = await acks.arrive(7)
    assert arrived and row["acknowledged_at"] is None
    assert all("acknowledged_at" not in sql for sql in executed)
    assert "role = %s" in executed[0], "the role is a parameter: driver by default"
    assert await acks.arrive(7, "pilot") is None, "only driver and passenger can arrive"


@pytest.mark.asyncio
async def test_resolving_a_short_or_empty_token_does_not_query(monkeypatch):
    called = {"n": 0}

    async def fake_one(sql, args=()):
        called["n"] += 1
        return None

    monkeypatch.setattr(acks.db, "fetch_one", fake_one)
    assert await acks.resolve("") is None
    assert await acks.resolve("short") is None
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_resolve_returns_only_the_public_booking_fields(monkeypatch):
    async def fake_one(sql, args=()):
        return {
            "booking_id": 1, "reference": "NL-ABC123", "service_type": "point_to_point",
            "vehicle_key": "toyota_alphard_vellfire", "pickup_at": PICKUP,
            "pickup_location": "Marina Bay Sands", "dropoff_location": "Raffles Hotel",
            "passengers": 2, "flight_number": None, "status": "confirmed",
            "role": "driver", "acknowledged_at": None, "arrived_at": None,
            "feedback_light": None,
        }

    monkeypatch.setattr(acks.db, "fetch_one", fake_one)
    out = await acks.resolve("x" * 43)
    assert out["pickup_at"] == "2026-11-25T18:00:00"
    assert not {"customer_name", "customer_email", "customer_phone", "admin_notes"} & set(out)