"""6 Dec 2026: car plate on the dispatch board, the register filling it in, the passenger told
again when it is added, and staff seeing and resending the confirmation emails."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import confirmations  # noqa: E402


@pytest.fixture
def board(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    row = {"id": 5, "reference": "NL-2UNCUN", "status": "in_progress", "driver_name": "Darren",
           "driver_phone": "+6596191711", "driver_email": "d@example.com", "driver_plate": None}
    log = []

    async def fetch_one(sql, args=()):
        return dict(row)

    async def execute(sql, args=()):
        log.append((" ".join(sql.split()), args))
        if sql.startswith("UPDATE bookings SET") and "WHERE id = %s" in sql and "COALESCE" not in sql:
            cols = [c.strip().split(" ")[0] for c in sql.split("SET", 1)[1].split("WHERE")[0].split(",")]
            for col, value in zip(cols, args):
                row[col] = value
        return 1

    async def nothing(*a, **k):
        return None

    async def send(booking, base, now):
        log.append(("send", booking.get("driver_plate")))
        return []

    async def release_passenger(bid):
        log.append(("release_passenger", bid))

    async def release_driver(bid):
        log.append(("release_driver", bid))

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw")
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(main.db, "fetch_one", fetch_one)
    monkeypatch.setattr(main.db, "execute", execute)
    monkeypatch.setattr(main, "_stamp_milestones", nothing)
    monkeypatch.setattr(main, "_link_register_driver", nothing)
    monkeypatch.setattr(confirmations, "send", send)
    monkeypatch.setattr(confirmations, "release_passenger", release_passenger)
    monkeypatch.setattr(confirmations, "release_driver", release_driver)
    monkeypatch.setattr(main, "_row_to_booking", lambda r: {"id": 5})
    return TestClient(main.app, raise_server_exceptions=False), row, log


def test_plate_is_saved_tidy_and_the_passenger_is_told_again(board):
    client, row, log = board
    r = client.patch("/api/admin/bookings/5", headers={"X-Admin-Passcode": "pw"},
                     json={"driver_name": "Darren", "driver_plate": " snd 1234 x "})
    assert r.status_code in (200, 500)       # the response model is stubbed; the steps matter
    assert row["driver_plate"] == "SND1234X"
    assert ("release_passenger", 5) in log
    assert ("send", "SND1234X") in log


def test_same_plate_does_not_resend(board):
    client, row, log = board
    row["driver_plate"] = "SND1234X"
    client.patch("/api/admin/bookings/5", headers={"X-Admin-Passcode": "pw"},
                 json={"driver_name": "Darren", "driver_plate": "SND1234X"})
    assert ("release_passenger", 5) not in log


def test_resend_to_driver(board, monkeypatch):
    client, row, log = board
    import main

    async def links(bid, request):
        return main.AckLinks(driver="d", passenger="p", base_url="b", messages=[])

    monkeypatch.setattr(main, "admin_booking_ack_links", links)
    r = client.post("/api/admin/bookings/5/resend", headers={"X-Admin-Passcode": "pw"},
                    json={"role": "driver"})
    assert r.status_code == 200
    assert ("release_driver", 5) in log and any(x[0] == "send" for x in log)
    assert client.post("/api/admin/bookings/5/resend", headers={"X-Admin-Passcode": "pw"},
                       json={"role": "someone"}).status_code == 422


def test_resend_refused_without_a_driver(board, monkeypatch):
    client, row, log = board
    row["driver_name"] = None
    r = client.post("/api/admin/bookings/5/resend", headers={"X-Admin-Passcode": "pw"},
                    json={"role": "passenger"})
    assert r.status_code == 422


def test_release_passenger_keeps_driver_update_wording(monkeypatch):
    deleted, claimed = [], []

    async def execute(sql, args):
        deleted.append(args)

    async def claim(bid, kind, now):
        claimed.append(kind)
        return True

    async def record(*a):
        pass

    monkeypatch.setattr(confirmations.db, "execute", execute)
    monkeypatch.setattr(confirmations.reminder_log, "claim", claim)
    monkeypatch.setattr(confirmations.reminder_log, "record", record)
    asyncio.run(confirmations.release_passenger(5))
    assert (5, "conf_passenger") in deleted and (5, confirmations.whatsapp_kind("passenger")) in deleted
    assert claimed == [confirmations.EARLY]


def test_plate_in_passenger_texts():
    b = {"reference": "NL-X", "pickup_at": __import__("datetime").datetime(2026, 12, 6, 22),
         "pickup_location": "T2", "driver_name": "Darren", "driver_plate": "SND1234X",
         "vehicle_key": "toyota_alphard_vellfire"}
    assert "Car:      SND1234X" in confirmations.body(b, "passenger", "L")
    assert "Car: SND1234X" in confirmations.whatsapp_text(b, "passenger", "L")
