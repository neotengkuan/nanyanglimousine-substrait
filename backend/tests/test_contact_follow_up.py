"""Asking a contactless case for details, and filling them in from a later message.

The reply's wording is a pure function; the follow-up is tested against stubbed cases so
the rules — which message updates what, and what counts as a real booking — are explicit.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import cases_chat  # noqa: E402
import triage  # noqa: E402

PHONE = "+65 9619 1711"


def a_triage(light="RED", available=True, intent="complaint"):
    return triage.Triage(light=light, reason="staff now", available=available,
                         intent=intent)


# ------------------------------------------------------------------ the reply

def test_a_contactless_red_message_asks_for_a_reference_or_number():
    assert cases_chat.needs_contact(
        a_triage(), booking_reference=None, phone=None) is True


def test_having_a_reference_means_no_need_to_ask():
    assert cases_chat.needs_contact(
        a_triage(), booking_reference="NL-ABC123", phone=None) is False


def test_having_a_number_means_no_need_to_ask():
    assert cases_chat.needs_contact(a_triage(), booking_reference=None, phone=PHONE) is False


@pytest.mark.parametrize("light", ["GREEN", "AMBER"])
def test_amber_asks_too_but_green_does_not(light):
    """AMBER asks only for a staff intent; GREEN never asks. See the intent tests below."""
    assert cases_chat.needs_contact(a_triage(light), booking_reference=None,
                                    phone=None) is (light == "AMBER")


@pytest.mark.parametrize("intent", ["booking", "fare_question", "change_booking", "other"])
def test_an_amber_booking_or_fare_question_never_asks(intent):
    """The live bug: a hesitant booking enquiry asked for a reference it could not have."""
    assert cases_chat.needs_contact(
        a_triage("AMBER", intent=intent), booking_reference=None, phone=None) is False


@pytest.mark.parametrize("intent", ["complaint", "driver_status", "lost_item"])
def test_an_amber_staff_intent_still_asks(intent):
    assert cases_chat.needs_contact(
        a_triage("AMBER", intent=intent), booking_reference=None, phone=None) is True


def test_red_asks_whatever_the_intent():
    assert cases_chat.needs_contact(
        a_triage("RED", intent="fare_question"), booking_reference=None, phone=None) is True


def test_the_ask_and_the_case_use_the_same_rule():
    """The ask must never appear without a case behind it, or vice versa."""
    for light in ("RED", "AMBER", "GREEN"):
        for intent in ("complaint", "driver_status", "lost_item", "booking",
                       "fare_question", "other", None):
            t = a_triage(light, intent=intent)
            assert cases_chat.should_store(t) is cases_chat.needs_person(t)


def test_an_unavailable_triage_never_asks():
    """No case is stored, so there is nothing to ask about — and the old reply is intact."""
    assert cases_chat.needs_contact(
        a_triage(available=False), booking_reference=None, phone=None) is False


def test_the_ask_keeps_the_assistants_answer():
    reply = cases_chat.reply_with_contact_request("The driver will call you.", PHONE)
    assert reply.startswith("The driver will call you.")
    assert "booking reference" in reply and "mobile number" in reply
    assert PHONE in reply


def test_the_ask_stands_alone_when_the_assistant_said_nothing():
    assert cases_chat.reply_with_contact_request("", PHONE).startswith(
        cases_chat.ASK_FOR_CONTACT.format(phone=PHONE)[:20])


# ------------------------------------------------------------------ extraction

@pytest.mark.parametrize(
    "text, expected",
    [
        ("my number is 9123 4567", "+6591234567"),
        ("call me on +65 9123 4567", "+6591234567"),
        ("+6591234567", "+6591234567"),
        ("6591234567", "+6591234567"),
        ("9123-4567", "+6591234567"),
        ("91234567 thanks", "+6591234567"),
    ],
)
def test_a_phone_is_found_however_it_is_typed(text, expected):
    assert cases_chat.phone_in(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "the driver is late",
        "order 12345678",          # 1 is not a mobile prefix: not a number
        "NL-ABC123",
        "",
    ],
)
def test_something_that_is_not_a_number_is_not_one(text):
    assert cases_chat.phone_in(text) is None


def test_a_reference_is_found():
    assert cases_chat.reference_in("sorry, NL-ABC123") == "NL-ABC123"
    assert cases_chat.reference_in("nothing here") is None


def test_a_typed_number_beats_the_number_the_page_already_had():
    assert cases_chat.contact_for("+6591111111", "call 9123 4567") == "+6591234567"


def test_the_page_number_is_used_when_the_message_has_none():
    assert cases_chat.contact_for("+6591111111", "driver is late") == "+6591111111"


def test_no_number_anywhere_is_no_contact():
    assert cases_chat.contact_for(None, "driver is late") is None


# ------------------------------------------------------------------- follow-up

@pytest.fixture
def world(monkeypatch):
    """Stub the case table and the booking lookup; record what the follow-up asked for."""
    state = {
        "open": {"id": 5, "origin": "chat", "status": "new", "contact": None,
                 "booking_reference": None},
        "bookings": {"NL-ABC123": "NL-ABC123"},
        "by_phone": {"+6591234567": "NL-PHONE1"},
        "patched": [],
    }

    async def open_case(conversation_id):
        return dict(state["open"]) if state["open"] else None

    async def set_contact(case_id, contact, reference=None):
        state["patched"].append((case_id, contact, reference))
        return {**state["open"], "contact": contact, "booking_reference": reference}

    async def known(reference):
        return reference in state["bookings"]

    async def booking_for_phone(phone):
        return state["by_phone"].get(phone)

    monkeypatch.setattr(cases_chat.cases, "open_case_for_conversation", open_case)
    monkeypatch.setattr(cases_chat.cases, "set_contact", set_contact)
    monkeypatch.setattr(cases_chat, "_known_booking", known)
    monkeypatch.setattr(cases_chat, "_booking_for_phone", booking_for_phone)
    return state


@pytest.mark.asyncio
async def test_a_reference_on_a_later_message_links_the_booking(world):
    case_id = await cases_chat.follow_up("sorry — NL-ABC123", conversation_id="c-1")
    assert case_id == 5
    assert world["patched"] == [(5, None, "NL-ABC123")]


@pytest.mark.asyncio
async def test_a_number_on_a_later_message_is_stored_and_finds_the_booking(world):
    await cases_chat.follow_up("my number is 9123 4567", conversation_id="c-1")
    (_, contact, reference), = world["patched"]
    assert contact == "+6591234567"
    assert reference == "NL-PHONE1", "the booking is linked from the number, not guessed"


@pytest.mark.asyncio
async def test_a_reference_that_is_not_a_booking_is_not_linked(world):
    """A typo must not put an invented reference in front of staff.

    With nothing else in the message, there is then nothing to write — so the case is left
    exactly as it was rather than being touched with an empty update.
    """
    assert await cases_chat.follow_up("NL-ZZZZZZ is my booking", conversation_id="c-1") is None
    assert world["patched"] == []


@pytest.mark.asyncio
async def test_a_real_number_still_counts_when_the_reference_was_a_typo(world):
    """The number is useful on its own, so a bad reference must not discard it."""
    await cases_chat.follow_up("NL-ZZZZZZ, my number is 9123 4567", conversation_id="c-1")
    (_, contact, reference), = world["patched"]
    assert contact == "+6591234567"
    assert reference == "NL-PHONE1"


@pytest.mark.asyncio
async def test_a_message_with_neither_does_nothing(world):
    assert await cases_chat.follow_up("driver is still late", conversation_id="c-1") is None
    assert world["patched"] == []


@pytest.mark.asyncio
async def test_with_no_open_case_there_is_nothing_to_update(world):
    world["open"] = None
    assert await cases_chat.follow_up("NL-ABC123", conversation_id="c-1") is None
    assert world["patched"] == []


@pytest.mark.asyncio
async def test_a_failure_never_raises(world, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("database down")

    monkeypatch.setattr(cases_chat.cases, "open_case_for_conversation", boom)
    assert await cases_chat.follow_up("NL-ABC123", conversation_id="c-1") is None


def test_phone_identity_tolerates_spelling():
    assert cases_chat.same_phone("+65 9123 4567", "91234567")
    assert cases_chat.same_phone("+6591234567", "6591234567")
    assert not cases_chat.same_phone("+6591234567", "+6591234568")
    assert not cases_chat.same_phone("123", "123"), "too short to be a mobile"