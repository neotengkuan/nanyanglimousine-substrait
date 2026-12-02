"""The WhatsApp link: encoding, the number, and the message body.

Nothing here sends anything. The tests exist because a broken query string is invisible
until a driver taps a link and lands in the wrong chat with half a message.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import whatsapp  # noqa: E402

PICKUP = datetime(2026, 11, 25, 18, 30)
ACK = "https://nanyang.example/ack/" + "D" * 43


def build(phone="+65 9123 4567", place="Marina Bay Sands, Tower 3 lobby"):
    return whatsapp.url(
        phone=phone, reference="NL-ABC123", pickup_at=PICKUP,
        pickup_location=place, ack_url=ACK,
    )


# -------------------------------------------------------------------- numbers

@pytest.mark.parametrize(
    "raw, digits",
    [
        ("+65 9123 4567", "6591234567"),
        ("+65-9123-4567", "6591234567"),
        ("6591234567", "6591234567"),
        ("(+65) 9123 4567", "6591234567"),
        # Singapore numbers given without +65 (2 Dec 2026: the chat passes them on as typed).
        ("81235220", "6581235220"),
        ("9619 1711", "6596191711"),
        ("61234567", "6561234567"),
    ],
)
def test_numbers_are_reduced_to_digits(raw, digits):
    assert whatsapp.normalise_number(raw) == digits


@pytest.mark.parametrize("raw", [None, "", "   ", "123", "9123"])
def test_a_number_too_short_for_wa_me_is_refused(raw):
    assert whatsapp.normalise_number(raw) is None
    assert build(phone=raw) is None


def test_the_plus_is_dropped_from_the_wa_me_host():
    link = build()
    assert link.startswith("https://wa.me/6591234567?text=")
    assert "+" not in link.split("?text=")[0]


# -------------------------------------------------------------------- message

def test_the_link_is_a_wa_me_url_with_an_encoded_body():
    link = build()
    parsed = urlparse(link)
    assert parsed.netloc == "wa.me" and parsed.path == "/6591234567"
    (text,) = parse_qs(parsed.query)["text"]
    assert "booking NL-ABC123" in text
    assert "Pickup 2026-11-25 18:30" in text
    assert "At Marina Bay Sands, Tower 3 lobby" in text
    assert ACK in text


def test_special_characters_survive_the_round_trip():
    """A place with &, ?, +, = and a slash must not truncate the message."""
    place = "Blk 12 & 14, #01-02 Suntec/Convention + walkway = gate?"
    link = build(place=place)
    (text,) = parse_qs(urlparse(link).query)["text"]
    assert place in text
    assert text.count("\n") == 3, "one line each for booking, pickup, place and link"


def test_nothing_in_the_link_is_double_encoded():
    link = build()
    assert "%25" not in link, "a literal % would mean the text was encoded twice"


def test_the_pickup_time_is_wall_clock_not_iso():
    assert "T" not in whatsapp.message_text(
        reference="NL-A", pickup_at=PICKUP, pickup_location="X", ack_url=ACK
    ).splitlines()[1]


# ------------------------------------------------------------------- endpoint

@pytest.fixture
def case_client(monkeypatch):
    from fastapi.testclient import TestClient
    import acks
    import cases
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(acks, "ensure_tokens", lambda bid: _coro(
        {"driver": "D" * 43, "passenger": "P" * 43}))

    async def fake_case(case_id):
        return {"id": case_id, "booking_reference": "NL-ABC123"}

    monkeypatch.setattr(cases, "get_case", fake_case)
    return TestClient(main.app), monkeypatch, main


def _wire_booking(monkeypatch, main, **fields):
    row = {
        "id": 7, "reference": "NL-ABC123", "pickup_at": PICKUP,
        "pickup_location": "Marina Bay Sands", "driver_phone": "+65 9123 4567",
        "customer_phone": "+65 9123 4001", "customer_email": None,
    }
    row.update(fields)

    async def fake_one(sql, args=()):
        return row

    monkeypatch.setattr(main.db, "fetch_one", fake_one)


def test_a_case_with_a_booking_and_a_phone_gets_a_link(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)
    body = client.get("/api/admin/cases/1/whatsapp", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["problem"] is None
    assert body["link"].startswith("https://wa.me/6591234567?text=")
    (text,) = parse_qs(urlparse(body["link"]).query)["text"]
    assert "NL-ABC123" in text and "2026-11-25 18:30" in text
    assert "D" * 43 in text, "the driver's own acknowledgement link"


def test_a_booking_without_a_phone_says_what_is_missing(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main, driver_phone=None)
    body = client.get("/api/admin/cases/1/whatsapp", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["link"] is None
    assert body["problem"] == "no driver phone on the booking"


def test_an_unusable_number_is_reported_not_linked(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main, driver_phone="123")
    body = client.get("/api/admin/cases/1/whatsapp", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["link"] is None and body["problem"]


def test_a_case_without_a_booking_is_a_404(case_client):
    client, monkeypatch, main = case_client
    import cases

    async def no_booking(case_id):
        return {"id": case_id, "booking_reference": None}

    monkeypatch.setattr(cases, "get_case", no_booking)
    assert client.get("/api/admin/cases/1/whatsapp",
                      headers={"X-Admin-Passcode": "pw"}).status_code == 404


def test_the_endpoint_sends_nothing(case_client):
    """A monkeypatched send that raises proves the handler does not use it."""
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)

    import httpx

    async def boom(*a, **k):
        raise AssertionError("the WhatsApp endpoint must not send anything")

    monkeypatch.setattr(httpx.AsyncClient, "send", boom)
    r = client.get("/api/admin/cases/1/whatsapp", headers={"X-Admin-Passcode": "pw"})
    assert r.status_code == 200
    assert r.json()["link"]


async def _coro(value):
    return value

# ------------------------------------------------------ the two buttons

def test_the_passenger_button_uses_the_passengers_own_link(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)
    body = client.get("/api/admin/cases/1/whatsapp?role=passenger",
                      headers={"X-Admin-Passcode": "pw"}).json()

    assert body["problem"] is None
    assert body["link"].startswith("https://wa.me/6591234001?text="), "the booking's own number"
    (text,) = parse_qs(urlparse(body["link"]).query)["text"]
    assert "P" * 43 in text, "the passenger's token, not the driver's"
    assert "D" * 43 not in text


def test_the_two_buttons_never_share_a_token(case_client):
    """A driver must not be able to acknowledge on the passenger's behalf."""
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)
    headers = {"X-Admin-Passcode": "pw"}
    driver = client.get("/api/admin/cases/1/whatsapp?role=driver", headers=headers).json()
    passenger = client.get("/api/admin/cases/1/whatsapp?role=passenger", headers=headers).json()
    assert driver["link"] != passenger["link"]


def test_the_driver_is_the_default_role(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)
    with_default = client.get("/api/admin/cases/1/whatsapp",
                              headers={"X-Admin-Passcode": "pw"}).json()
    explicit = client.get("/api/admin/cases/1/whatsapp?role=driver",
                          headers={"X-Admin-Passcode": "pw"}).json()
    assert with_default == explicit


def test_a_passenger_with_no_number_says_so(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main, customer_phone="")
    body = client.get("/api/admin/cases/1/whatsapp?role=passenger",
                      headers={"X-Admin-Passcode": "pw"}).json()
    assert body["link"] is None
    assert body["problem"] == "no passenger phone on the booking"


def test_an_unknown_role_is_rejected(case_client):
    client, monkeypatch, main = case_client
    _wire_booking(monkeypatch, main)
    r = client.get("/api/admin/cases/1/whatsapp?role=cousin",
                   headers={"X-Admin-Passcode": "pw"})
    assert r.status_code == 422


# ---- Reminders on WhatsApp (2 Dec 2026) ----------------------------------------------

def test_wanted_mirrors_the_email_rule():
    b = {"driver_phone": "+65 8111 2222", "customer_phone": "+65 9333 4444",
         "driver_acked_at": None, "passenger_acked_at": None}
    assert whatsapp.wanted(b, "ack") == [("driver", "+65 8111 2222"), ("passenger", "+65 9333 4444")]
    b["driver_acked_at"] = PICKUP
    assert whatsapp.wanted(b, "ack") == [("passenger", "+65 9333 4444")]
    assert whatsapp.wanted(b, "arrival") == [("driver", "+65 8111 2222"), ("passenger", "+65 9333 4444")]
    b["passenger_arrived_at"] = PICKUP
    assert whatsapp.wanted(b, "arrival") == [("driver", "+65 8111 2222")]
    assert whatsapp.wanted(b, "feedback") == [("driver", "+65 8111 2222"), ("passenger", "+65 9333 4444")]


def test_log_kinds_fit_the_column():
    for kind in ("ack", "arrival"):
        for role in ("driver", "passenger"):
            assert len(whatsapp.log_kind(kind, role)) <= 16
    kinds = ("ack", "arrival", "feedback")
    assert all(len(whatsapp.log_kind(k, r)) <= 16 for k in kinds for r in ("driver", "passenger"))
    assert len({whatsapp.log_kind(k, r) for k in kinds for r in ("driver", "passenger")}) == 6


def test_reminder_link_carries_the_whole_message():
    text = whatsapp.reminder_text(kind="arrival", role="driver", reference="NL-ABC123",
                                  pickup_at=PICKUP, pickup_location="T1 & T2 arrival hall", link=ACK)
    link = whatsapp.link_for("+65 9123 4567", text)
    parsed = urlparse(link)
    assert parsed.path == "/6591234567"
    body = parse_qs(parsed.query)["text"][0]
    assert body == text and "I've arrived" in body and ACK in body and "T1 & T2" in body
    assert f"{ACK}#details" in body, "every reminder carries the update-details link"
    assert whatsapp.link_for("123", text) is None


def test_mode_falls_back_to_click_until_business_is_connected(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODE", "business")
    monkeypatch.delenv("WHATSAPP_ORIGINATION_ID", raising=False)
    assert whatsapp.mode() == "click"
    monkeypatch.setenv("WHATSAPP_ORIGINATION_ID", "phone-number-id-123")
    assert whatsapp.mode() == "business"
    monkeypatch.delenv("WHATSAPP_MODE")
    assert whatsapp.mode() == "click"
