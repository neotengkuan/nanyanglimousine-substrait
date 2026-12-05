"""2 Dec 2026: Confirm on the dispatch board tells the driver and the passenger, once each."""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import confirmations  # noqa: E402

NOW = datetime(2026, 12, 2, 16, 50)


def booking(**over):
    b = {"booking_id": 9, "reference": "NL-B7LPRN", "status": "confirmed",
         "pickup_at": NOW + timedelta(hours=1), "pickup_location": "Changi Airport Terminal 2",
         "dropoff_location": "Marina Bay Sands", "vehicle_key": None, "customer_name": "Wong",
         "customer_email": "p@example.com", "customer_phone": "81235220",
         "driver_name": "anthony", "driver_email": "d@example.com", "driver_phone": "96191711",
         "driver_plate": "SLA1234X", "flight_number": "SQ799", "passengers": 5, "notes": "Infant seat"}
    b.update(over)
    return b


def test_ready_needs_confirmed_and_a_driver():
    assert confirmations.ready(booking())
    assert confirmations.ready(booking(status="in_progress"))
    assert not confirmations.ready(booking(status="pending"))
    assert not confirmations.ready(booking(status="completed"))
    assert not confirmations.ready(booking(driver_name="  "))


def test_passenger_message_names_the_driver_and_driver_message_the_passenger():
    p = confirmations.body(booking(), "passenger", "https://x/ack/T")
    d = confirmations.body(booking(), "driver", "https://x/ack/T")
    assert "Your booking is confirmed." in p and "anthony" in p and "96191711" in p and "SLA1234X" in p
    assert "You have a new job." in d and "Wong" in d and "81235220" in d and "SQ799" in d
    assert "https://x/ack/T#details" in p and "https://x/ack/T" in d
    assert confirmations.subject(booking(), "driver") == "New job NL-B7LPRN"
    assert confirmations.subject(booking(), "passenger") == "Booking confirmed NL-B7LPRN"
    w = confirmations.whatsapp_text(booking(), "passenger", "https://x/ack/T")
    assert "Driver: anthony" in w and "Driver phone: 96191711" in w


def test_kinds_fit_the_16_character_column():
    for role in confirmations.ROLES:
        assert len(confirmations.email_kind(role)) <= 16
        assert len(confirmations.whatsapp_kind(role)) <= 16


def _fake(monkeypatch, claimed: set, mails: list, fail=None):
    async def tokens(_id):
        return {"driver": "D" * 10, "passenger": "P" * 10}

    async def claim(bid, kind, at):
        if (bid, kind) in claimed:
            return False
        claimed.add((bid, kind))
        return True

    async def record(*a):
        return None

    async def send_email(b, role, address, link):
        mails.append((role, address, link))
        return fail

    monkeypatch.setattr(confirmations.acks, "ensure_tokens", tokens)
    monkeypatch.setattr(confirmations.reminder_log, "claim", claim)
    monkeypatch.setattr(confirmations.reminder_log, "record", record)
    monkeypatch.setattr(confirmations, "_send_email", send_email)


def test_both_told_once(monkeypatch):
    claimed, mails = set(), []
    _fake(monkeypatch, claimed, mails)
    first = asyncio.run(confirmations.send(booking(), "https://book", NOW))
    again = asyncio.run(confirmations.send(booking(), "https://book", NOW))
    assert sorted(first) == ["driver", "passenger"] and again == []
    assert ("driver", "d@example.com", "https://book/ack/DDDDDDDDDD") in mails and len(mails) == 2


def test_nothing_while_pending_and_missing_email_is_not_claimed(monkeypatch):
    claimed, mails = set(), []
    _fake(monkeypatch, claimed, mails)
    assert asyncio.run(confirmations.send(booking(status="pending"), "https://book", NOW)) == []
    assert asyncio.run(confirmations.send(booking(customer_email=None), "https://book", NOW)) == ["driver"]
    assert (9, "conf_passenger") not in claimed
    # The address added later still gets it.
    assert asyncio.run(confirmations.send(booking(), "https://book", NOW)) == ["passenger"]


def test_failed_send_is_not_counted(monkeypatch):
    claimed, mails = set(), []
    _fake(monkeypatch, claimed, mails, fail="driver: SMTPServerDisconnected")
    assert asyncio.run(confirmations.send(booking(), "https://book", NOW)) == []


def test_driver_sees_the_note_without_the_customer_price():
    note = ("Chat booking LBS-20261203181634-450. Service as booked: Airport Arrival. 2nd stop: hotel boss. "
            "Adults 2, children 3, age 1 years old, 2 years old and 3 years old. Charges: Airport Arrival "
            "base fare S$95.00; Malaysia / cross-border surcharge S$100.00. Chat total S$1,776.00.")
    d = confirmations.body(booking(notes=note), "driver", "https://x/ack/T")
    assert "2nd stop: hotel boss" in d and "children 3" in d
    assert "S$" not in d and "Charges" not in d and "Chat total" not in d
    assert "I can't do this job" in d and "phone, email or car plate" in d
    assert confirmations.driver_notes("Wheelchair. Charges: x S$1. Chat total S$1.00. Call on arrival") \
        == "Wheelchair. Call on arrival"
    p = confirmations.body(booking(notes=note), "passenger", "https://x/ack/T")
    assert "phone, email or flight" in p


def test_new_driver_email_frees_only_the_driver_email_mark(monkeypatch):
    """5 Dec 2026: a driver's address fixed after Confirm (yahoo → gmail) got nothing, because
    the first attempt had already claimed the confirmation. A changed address frees that claim."""
    deleted = []

    async def execute(sql, args):
        deleted.append(args)
        return 1

    monkeypatch.setattr(confirmations.db, "execute", execute)
    asyncio.run(confirmations.release_driver_email(9))
    assert deleted == [(9, "conf_driver")]


def test_dispatch_save_releases_on_a_changed_driver_email():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    assert "SELECT id, driver_name, driver_email FROM bookings" in src
    assert "await confirmations.release_driver_email(booking_id)" in src
