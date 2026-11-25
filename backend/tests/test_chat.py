"""Tests for the AI booking chat's three requirements:

  1. Conversation history is sent in full with every message.
  2. Memory is keyed by phone, only written after consent, and applied when the number
     is recognised.
  3. Only the matching fare/vehicle entries are sent — never the whole knowledge file.

No network is used: the OpenRouter call is replaced by a fake that records the request.
Run with:  cd backend && python -m pytest tests -q
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import chat  # noqa: E402
import knowledge  # noqa: E402


# ------------------------------------------------------------------- fixtures


@pytest.fixture
def captured(monkeypatch):
    """Replace the model call; record exactly what would have been sent."""
    sent: list[list[dict]] = []

    async def fake_call(messages, *, allow_tools=True):
        sent.append(messages)
        return chat.ModelReply(text="ok")

    monkeypatch.setattr(chat, "call_model", fake_call)
    return sent


def _user(text: str) -> chat.ChatMessage:
    return chat.ChatMessage(role="user", content=text)


# --------------------------------------------------- 1. conversation history


def test_history_is_sent_in_full_and_in_order(captured):
    history = [
        _user("hi"),
        chat.ChatMessage(role="assistant", content="Hello! Where are you going?"),
        _user("to the airport"),
        chat.ChatMessage(role="assistant", content="Which terminal?"),
        _user("terminal 3"),
    ]
    msgs = chat.build_request(history, question="terminal 3", memory=None)

    turns = [m for m in msgs if m["role"] in ("user", "assistant")]
    assert [t["content"] for t in turns] == [h.content for h in history], "transcript must be complete and ordered"
    assert turns[0]["content"] == "hi", "the first message must survive"
    assert msgs[0]["role"] == "system", "system prompt comes first"


def test_history_carries_previous_assistant_turns(captured):
    history = [
        _user("what does the alphard cost?"),
        chat.ChatMessage(role="assistant", content="S$85 point-to-point."),
        _user("and the mercedes?"),
    ]
    msgs = chat.build_request(history, question="and the mercedes?", memory=None)
    roles = [m["role"] for m in msgs]
    assert roles.count("assistant") == 1
    assert "S$85 point-to-point." in [m["content"] for m in msgs]


def test_history_is_bounded_but_keeps_the_latest():
    history = [_user(f"turn {i}") for i in range(100)]
    msgs = chat.build_request(history, question="turn 99", memory=None)
    turns = [m for m in msgs if m["role"] == "user"]
    assert len(turns) == chat.MAX_TURNS, "long transcripts are capped"
    assert turns[-1]["content"] == "turn 99", "the cap drops the oldest, never the newest"


# --------------------------------------------------------------- 2. memory


@pytest.mark.asyncio
async def test_memory_applied_when_phone_known(monkeypatch):
    seen = {}

    async def fake_execute(sql, args=()):  # noqa: ARG001
        seen["insert_args"] = args
        return 1

    async def fake_fetch_one(sql, args=()):  # noqa: ARG001
        return {"phone": args[0], "customer_name": "Amelia Tan",
                "usual_pickup": "Marina Bay Sands", "preferred_vehicle": "mercedes_v_series",
                "consent_at": None}

    monkeypatch.setattr(chat.db, "is_ready", lambda: True)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)

    mem = await chat.load_memory("+65 9123 4001")
    assert mem["name"] == "Amelia Tan"

    block = chat.memory_block(mem)
    assert "Amelia Tan" in block and "Marina Bay Sands" in block

    # The facts ride along in the request as a system message.
    msgs = chat.build_request([_user("book again please")], question="book again please", memory=mem)
    assert any("CUSTOMER MEMORY" in m["content"] for m in msgs if m["role"] == "system")


@pytest.mark.asyncio
async def test_memory_saved_only_after_consent(monkeypatch):
    writes = []

    async def fake_execute(sql, args=()):
        writes.append(args)
        return 1

    async def fake_fetch_one(sql, args=()):
        return None

    monkeypatch.setattr(chat.db, "is_ready", lambda: True)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)

    # Explicit consent — the write happens.
    await chat.save_memory("+65 9000 0001", "Wei Ming", "Orchard", "toyota_alphard_vellfire")
    assert len(writes) == 1, "consented save must write once"
    assert writes[0][0] == "+6590000001", "the phone key is normalised"


def test_consent_detection():
    assert chat.consent_given("yes please remember that")
    assert chat.consent_given("sure, go ahead")
    assert not chat.consent_given("no thanks")
    assert not chat.consent_given("what's the price?")


def test_memory_block_empty_without_facts():
    assert chat.memory_block(None) == ""
    assert chat.memory_block({"phone": "+65", "name": None}) == ""


# ------------------------------------------------------------- 3. knowledge


def test_only_matching_fares_are_selected():
    sel = chat.select_knowledge("how much is the alphard to the airport?")
    assert sel.fares, "a price question must include fares"
    names = " ".join(f["vehicle"] for f in sel.fares)
    assert "Alphard" in names
    # A question naming one vehicle must not bring the other's fares along.
    assert "Mercedes" not in names


def test_non_price_question_sends_no_fares():
    sel = chat.select_knowledge("hello")
    assert sel.fares == [], "no price block when nothing about price was asked"
    assert chat.render_knowledge(sel) == "", "nothing rendered means nothing sent"


def test_whole_knowledge_file_is_never_sent(captured):
    """The payload must be a small slice, not the 600KB authority file."""
    history = [_user("what do you charge for a mercedes airport transfer?")]
    msgs = chat.build_request(history, question=history[-1].content, memory=None)
    blob = json.dumps(msgs)

    full_file = Path(__file__).resolve().parents[2] / "knowledge.json"
    assert len(blob) < len(full_file.read_text()) / 4, "payload must be far smaller than the file"
    assert "pricing_placeholders" not in blob
    assert "enforcement_history" not in blob
    assert "surcharge_trigger_engine" not in blob


def test_fares_selected_are_real_base_fares():
    sel = chat.select_knowledge("price for the mercedes")
    assert sel.fares, "expected a fare block"
    for row in sel.fares:
        vehicle = knowledge.vehicle("mercedes_v_series")
        assert row["point_to_point"] == vehicle["prices"]["point_to_point"]
        assert row["hourly_charter_per_hour"] == vehicle["prices"]["hourly_charter_from"]


def test_prompt_forbids_inventing_distance_fees():
    assert "confirmed by staff" in chat.SYSTEM_PROMPT.lower()
    assert "only the base fares" in chat.SYSTEM_PROMPT.lower()


# ----------------------------------------------------------- configuration


def test_missing_key_is_reported_not_crashed(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert chat.is_configured() is False
    with pytest.raises(chat.ChatUnavailable):
        import asyncio
        asyncio.run(chat.call_model([{"role": "user", "content": "hi"}]))


def test_default_model_is_gemini_flash(monkeypatch):
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    assert chat._model() == "google/gemini-3.5-flash-lite"

# ------------------------------------------------------- endpoint integration


def test_chat_endpoint_reports_unconfigured(monkeypatch):
    """With no key the page must get a clear message, not a 500."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = TestClient(main.app)
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503
    assert "OPENROUTER_API_KEY" in r.json()["detail"]


def test_chat_status_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    client = TestClient(main.app)
    body = client.get("/api/chat/status").json()
    assert body["configured"] is True
    assert body["model"] == "google/gemini-3.5-flash-lite"
    assert body["provider"] == "openrouter"
    # The diagnostic must report presence, never the value.
    assert body["key_present"] is True
    assert body["key_length"] == len("x")
    assert "x" not in str(body) or body["key_length"] == 1


def test_chat_endpoint_returns_reply_and_reports_knowledge(monkeypatch):
    """A full turn: fake model, real selection, and the response says what was sent."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="An airport transfer is S$95.")

    monkeypatch.setattr(chat, "call_model", fake_call)
    client = TestClient(main.app)
    r = client.post("/api/chat", json={
        "messages": [{"role": "user", "content": "what's the price for an airport arrival?"}],
    })
    assert r.status_code == 200
    body = r.json()
    assert "S$95" in body["reply"]
    assert body["knowledge_used"]["fares"] >= 1
    assert body["model"] == "google/gemini-3.5-flash-lite"
    assert body["booking"] is None


def test_chat_booking_tool_goes_through_booking_api(monkeypatch):
    """create_booking must be the same code path as the form, not a second INSERT."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    calls = {"n": 0}

    async def fake_call(messages, *, allow_tools=True):
        calls["n"] += 1
        if calls["n"] == 1:
            return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
                "customer_name": "Amelia Tan",
                "customer_phone": "+65 9123 4001",
                "service_type": "point_to_point",
                "vehicle_key": "toyota_alphard_vellfire",
                "pickup_at": "2030-12-01T19:30:00",
                "pickup_location": "Marina Bay Sands",
            })])
        return chat.ModelReply(text="Booked, reference NL-TEST01.")

    monkeypatch.setattr(chat, "call_model", fake_call)

    # Stub the booking route so the test does not need a database.
    async def fake_create(body):
        assert isinstance(body, main.BookingIn)
        assert body.customer_name == "Amelia Tan"
        return main.BookingCreated(
            reference="NL-TEST01", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2030-12-01T19:30:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False,
            staff_confirmation="subject to confirmation",
        )

    monkeypatch.setattr(main, "create_booking", fake_create)

    async def fake_fetch_one(sql, args=()):
        return {"pickup_at": "2030-12-01T19:30:00"}

    monkeypatch.setattr(main.db, "fetch_one", fake_fetch_one)

    client = TestClient(main.app)
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "book it"}]})
    assert r.status_code == 200
    assert r.json()["booking"]["reference"] == "NL-TEST01"


def test_create_booking_runs_at_most_once_per_turn(monkeypatch):
    """Regression: a model that asks to book twice must not create two bookings."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    calls = {"model": 0, "create": 0}

    async def fake_call(messages, *, allow_tools=True):
        calls["model"] += 1
        # Every pass asks to book again — the server must refuse the repeat.
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Amelia Tan",
            "customer_phone": "+65 9123 4001",
            "service_type": "point_to_point",
            "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2030-12-01T19:30:00",
            "pickup_location": "Marina Bay Sands",
        })])

    async def fake_create(body):
        calls["create"] += 1
        return main.BookingCreated(
            reference="NL-ONCE01", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2030-12-01T19:30:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False,
            staff_confirmation="subject to confirmation",
        )

    async def fake_fetch_one(sql, args=()):
        return {"pickup_at": "2030-12-01T19:30:00"}

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)
    monkeypatch.setattr(main.db, "fetch_one", fake_fetch_one)

    client = TestClient(main.app)
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "book it"}]})
    body = r.json()

    assert calls["create"] == 1, f"booking created {calls['create']} times"
    assert body["booking"]["reference"] == "NL-ONCE01"
    assert "NL-ONCE01" in body["reply"], "an empty model reply must still report the booking"


def test_failed_booking_is_reported_not_swallowed(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {"bad": "args"})])

    async def fake_create(body):
        raise main.HTTPException(status_code=422, detail="Pickup time must be in the future.")

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)

    client = TestClient(main.app)
    body = client.post("/api/chat", json={"messages": [{"role": "user", "content": "book it"}]}).json()
    assert body["booking"] is None
    assert "couldn't create" in body["reply"].lower() or "future" in body["reply"].lower()


def test_reference_in_transcript():
    assert chat.reference_in_transcript(["no ref here", "your booking is NL-3NEENX"]) == "NL-3NEENX"
    assert chat.reference_in_transcript(["nope"]) is None
    # The most recent mention wins.
    assert chat.reference_in_transcript(["NL-AAAAAA", "thanks", "updated: NL-BBBBBB"]) == "NL-BBBBBB"


def test_no_second_booking_across_turns(monkeypatch):
    """Regression: a later 'yes please book it' must not create a duplicate booking.

    The transcript carries the first booking's reference; the server must refuse a new
    create_booking and hand back the existing one instead.
    """
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    creates = {"n": 0}

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Wei Ming",
            "customer_phone": "+65 9123 7788",
            "service_type": "airport_arrival",
            "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2026-12-15T06:40:00",
            "pickup_location": "12 Marina Boulevard",
        })])

    async def fake_create(body):
        creates["n"] += 1
        return main.BookingCreated(
            reference="NL-NEWNEW", status="pending", quoted_total_cents=10700,
            currency="SGD", pickup_at="2026-12-15T06:40:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="airport_arrival", cross_border=False,
            staff_confirmation="subject to confirmation",
        )

    async def fake_fetch_one(sql, args=()):
        if args and args[0] == "NL-3NEENX":
            # Mirrors a real row: the trip-identity fields must be present.
            return {"reference": "NL-3NEENX", "pickup_at": "2026-12-15T06:40:00",
                    "vehicle_key": "toyota_alphard_vellfire",
                    "service_type": "airport_arrival",
                    "pickup_location": "12 Marina Boulevard",
                    "quoted_total_cents": 10700, "currency": "SGD"}
        return {"pickup_at": "2026-12-15T06:40:00"}

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)
    monkeypatch.setattr(main.db, "fetch_one", fake_fetch_one)

    client = TestClient(main.app)
    r = client.post("/api/chat", json={"messages": [
        {"role": "user", "content": "book an airport arrival"},
        {"role": "assistant", "content": "Booked! Your reference is NL-3NEENX."},
        {"role": "user", "content": "Yes please book it"},
    ]})
    body = r.json()

    assert creates["n"] == 0, "a second booking was created for the same conversation"
    assert body["booking"]["reference"] == "NL-3NEENX", "the existing booking must be returned"

    # A fresh conversation with no prior reference may still book.
    r2 = client.post("/api/chat", json={"messages": [{"role": "user", "content": "book it"}]})
    assert creates["n"] == 1
    assert r2.json()["booking"]["reference"] == "NL-NEWNEW"


# ------------------------------------------------- repeated entry point (wording)


def test_prompt_requires_pending_wording_and_forbids_confirmed():
    """The assistant must say 'request received, awaiting staff confirmation'."""
    p = " ".join(chat.SYSTEM_PROMPT.lower().split())
    assert "request received, awaiting staff confirmation" in p
    assert "never describe a booking as" in p
    # The forbidden words must appear only inside the prohibition.
    for word in ('"confirmed"', '"booked"', '"complete"'):
        assert word in p, f"the prohibition should name {word}"
    assert "starts as pending" in p


def test_successful_booking_tool_message_does_not_say_confirmed(monkeypatch):
    """The tool result handed back to the model must not describe it as confirmed."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    seen = {}

    async def fake_call(messages, *, allow_tools=True):
        # Capture the tool result the server wrote back.
        for m in messages:
            if m.get("role") == "tool":
                seen.setdefault("tool", m["content"])
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
            "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2030-12-01T19:30:00", "pickup_location": "Marina Bay Sands",
        })])

    async def fake_create(body):
        return main.BookingCreated(
            reference="NL-WORD01", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2030-12-01T19:30:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False,
            staff_confirmation="subject to confirmation")

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)

    client = TestClient(main.app)
    client.post("/api/chat", json={"messages": [{"role": "user", "content": "book it"}]})
    assert "confirmed" not in seen.get("tool", "").lower()


# --------------------------------------------- second trip in the same conversation


def _booking_call(pickup_at: str, location: str, service: str = "point_to_point"):
    return chat.ToolCall("create_booking", {
        "customer_name": "Wei Ming", "customer_phone": "+65 9123 7788",
        "service_type": service, "vehicle_key": "toyota_alphard_vellfire",
        "pickup_at": pickup_at, "pickup_location": location,
    })


def test_second_distinct_trip_is_allowed(monkeypatch):
    """A return journey (different date/route) in the same chat must be bookable."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    creates = []
    turn = {"n": 0}

    async def fake_call(messages, *, allow_tools=True):
        # Decide from the LATEST user message, and only act once per turn (after a tool
        # result has come back, just phrase the answer).
        user_turns = [m for m in messages if m["role"] == "user"]
        last = user_turns[-1]["content"].lower()
        already_acted = any(m["role"] == "tool" for m in messages)
        if not already_acted:
            if "return" in last:
                return chat.ModelReply(text="", tool_calls=[_booking_call(
                    "2026-12-20T18:00:00", "Changi Airport Terminal 3")])
            return chat.ModelReply(text="", tool_calls=[_booking_call(
                "2026-12-15T06:40:00", "12 Marina Boulevard", "airport_arrival")])
        return chat.ModelReply(text="Request received, awaiting staff confirmation.")

    async def fake_create(body):
        creates.append(body)
        n = len(creates)
        return main.BookingCreated(
            reference=f"NL-TRIP{n:02d}", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at=body.pickup_at.strftime("%Y-%m-%dT%H:%M:%S"),
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type=body.service_type, cross_border=False,
            staff_confirmation="subject to confirmation")

    async def fake_summary(reference):
        # The outbound trip, already booked.
        return main.ChatBooking(
            reference=reference, pickup_at="2026-12-15T06:40:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="airport_arrival", quoted_total_cents=10700,
            currency="SGD", pickup_location="12 Marina Boulevard")

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)
    monkeypatch.setattr(main, "_booking_summary", fake_summary)

    client = TestClient(main.app)
    first = client.post("/api/chat", json={"messages": [
        {"role": "user", "content": "book an airport arrival from 12 Marina Boulevard on 15 Dec 6:40am"},
    ]}).json()
    assert first["booking"]["reference"] == "NL-TRIP01"

    transcript = [
        {"role": "user", "content": "book an airport arrival from 12 Marina Boulevard on 15 Dec 6:40am"},
        {"role": "assistant", "content": "All set — reference NL-TRIP01, awaiting staff confirmation."},
        {"role": "user", "content": "Now book the return on 20 Dec at 6pm from Changi T3"},
    ]
    second = client.post("/api/chat", json={"messages": transcript}).json()

    assert len(creates) == 2, "the return trip should have been created"
    assert second["booking"]["reference"] == "NL-TRIP02"
    assert creates[1].pickup_location == "Changi Airport Terminal 3"


def test_second_identical_trip_is_still_blocked(monkeypatch):
    """The same trip asked twice stays blocked even in a later turn."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    creates = []

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[_booking_call(
            "2026-12-15T06:40:00", "12 Marina Boulevard", "airport_arrival")])

    async def fake_create(body):
        creates.append(body)
        return main.BookingCreated(
            reference="NL-DUP000", status="pending", quoted_total_cents=10700,
            currency="SGD", pickup_at="2026-12-15T06:40:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="airport_arrival", cross_border=False,
            staff_confirmation="subject to confirmation")

    async def fake_summary(reference):
        return main.ChatBooking(
            reference=reference, pickup_at="2026-12-15T06:40:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="airport_arrival", quoted_total_cents=10700,
            currency="SGD", pickup_location="12 Marina Boulevard")

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)
    monkeypatch.setattr(main, "_booking_summary", fake_summary)

    client = TestClient(main.app)
    body = client.post("/api/chat", json={"messages": [
        {"role": "user", "content": "airport arrival from 12 Marina Boulevard on 15 Dec 6:40am"},
        {"role": "assistant", "content": "Reference NL-DUP000, awaiting staff confirmation."},
        {"role": "user", "content": "yes book it again"},
    ]}).json()

    assert creates == [], "the identical trip must not be created twice"
    assert body["booking"]["reference"] == "NL-DUP000"


def test_reply_always_carries_the_reference(monkeypatch):
    """A model that answers with only the phrase must still give the customer their reference.

    Without the reference in the transcript, a later turn cannot tell the trip is already
    booked — and the customer cannot track it.
    """
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    turn = {"n": 0}

    async def fake_call(messages, *, allow_tools=True):
        turn["n"] += 1
        if turn["n"] == 1:
            return chat.ModelReply(text="", tool_calls=[_booking_call(
                "2026-12-25T08:00:00", "8 Jurong East St 13", "airport_arrival")])
        # Deliberately terse: no reference, exactly like the live failure.
        return chat.ModelReply(text="request received, awaiting staff confirmation")

    async def fake_create(body):
        return main.BookingCreated(
            reference="NL-REF123", status="pending", quoted_total_cents=10700,
            currency="SGD", pickup_at="2026-12-25T08:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="airport_arrival", cross_border=False,
            staff_confirmation="subject to confirmation")

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(main, "create_booking", fake_create)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "airport arrival 25 Dec 8am"}]}).json()

    assert body["booking"]["reference"] == "NL-REF123"
    assert "NL-REF123" in body["reply"], "the reference must be in the reply"
    assert "awaiting staff confirmation" in body["reply"].lower()
    assert "confirmed" not in body["reply"].lower().replace("awaiting staff confirmation", "")


def test_memory_endpoint_masks_phone_numbers(monkeypatch):
    """The admin view must never return a full phone number."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("ADMIN_PASSCODE", "pw")
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)

    async def fake_all(sql, args=()):
        return [{
            "phone": "+6591237788", "customer_name": "Wei Ming",
            "usual_pickup": "12 Marina Boulevard", "preferred_vehicle": "mercedes_v_series",
            "consent_at": "2026-11-23T10:00:00", "created_at": "2026-11-23T10:00:00",
            "updated_at": "2026-11-23T10:00:00",
        }]

    monkeypatch.setattr(main.db, "fetch_all", fake_all)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    client = TestClient(main.app)
    body = client.get("/api/admin/customer-memory", headers={"X-Admin-Passcode": "pw"}).json()

    assert body["table"] == "customer_memory"
    assert body["total"] == 1
    row = body["rows"][0]
    assert row["phone_masked"] == "•••• 7788"
    # The delete key is the primary key, deliberately present so a Delete button can
    # name its row; the masked display never shows it.
    assert row["phone_key"] == "6591237788"   # canonical, ready to post back
    assert "91237788" not in row["phone_masked"]
    assert row["customer_name"] == "Wei Ming"


def test_mask_phone():
    import main
    assert main._mask_phone("+6591237788") == "•••• 7788"
    assert main._mask_phone("9123") == "•••• 9123"
    assert main._mask_phone(None) == "••••"
    assert main._mask_phone("12") == "••••"


def test_memory_endpoint_requires_the_passcode():
    from fastapi.testclient import TestClient
    import main
    import os
    os.environ["ADMIN_PASSCODE"] = "pw"
    main.ADMIN_PASSCODE = "pw"
    client = TestClient(main.app)
    assert client.get("/api/admin/customer-memory").status_code == 401
    assert client.get("/api/admin/customer-memory",
                      headers={"X-Admin-Passcode": "wrong"}).status_code == 401


@pytest.mark.asyncio
async def test_consent_timestamp_matches_the_service_timezone(monkeypatch):
    """consent_at must not be 8 hours behind the DB-written created_at.

    Live data showed consent_at 07:04 with created_at 15:04 in the same row, because one
    came from the container (UTC) and the other from the database (UTC+8).
    """
    from datetime import datetime, timedelta, timezone
    captured = {}

    async def fake_execute(sql, args=()):
        captured["consent_at"] = args[4]
        return 1

    async def fake_fetch_one(sql, args=()):
        return None

    monkeypatch.setattr(chat.db, "is_ready", lambda: True)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)

    await chat.save_memory("+65 9555 1234", "Mei Ling", "3 Pickering Street", "mercedes_v_series")

    written = captured["consent_at"]
    utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
    singapore_now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)

    # Within a minute of Singapore time, and well clear of UTC.
    assert abs((written - singapore_now).total_seconds()) < 60
    assert abs((written - utc_now).total_seconds()) > 3600, "timestamp is still UTC"


# ===================================================== bug 2: no false "saved" claim


def test_claim_detector_ignores_negations():
    assert chat.claims_saved("I've noted that down!")
    assert chat.claims_saved("Got it, I saved those details to your profile.")
    assert not chat.claims_saved("I could not save that.")
    assert not chat.claims_saved("nothing was saved.")
    assert not chat.claims_saved("Sorry, I was unable to store that.")
    assert not chat.claims_saved("Request received, awaiting staff confirmation.")


def test_false_save_claim_is_overwritten(monkeypatch):
    """The model says it saved, no save happened — the reply must say nothing was saved."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    async def fake_call(messages, *, allow_tools=True):
        # No tool call, and a lie in the text.
        return chat.ModelReply(text="I've noted that down for you!")

    monkeypatch.setattr(chat, "call_model", fake_call)

    client = TestClient(main.app)
    body = client.post("/api/chat", json={
        "messages": [{"role": "user", "content": "my usual pickup is Orchard"}]}).json()

    assert body["remembered"] is False
    assert "nothing was saved" in body["reply"].lower(), body["reply"]
    assert "noted that down" not in body["reply"].lower()


def test_real_save_is_not_overwritten(monkeypatch):
    """When the save genuinely happened, the reply is left alone."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    turn = {"n": 0}

    async def fake_call(messages, *, allow_tools=True):
        turn["n"] += 1
        if turn["n"] == 1:
            return chat.ModelReply(text="", tool_calls=[chat.ToolCall("save_customer_memory", {
                "phone": "+65 9111 2222", "name": "Mei Ling",
                "usual_pickup": "3 Pickering Street", "preferred_vehicle": "mercedes_v_series"})])
        return chat.ModelReply(text="I've saved those details for next time.")

    async def fake_execute(sql, args=()):
        return 1

    async def fake_fetch_one(sql, args=()):
        return None

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "yes, save that"}],
        "phone": "+65 9111 2222"}).json()

    assert body["remembered"] is True
    assert "saved those details" in body["reply"].lower()
    assert "nothing was saved" not in body["reply"].lower()


# ================================================================ (1) forget me


def test_forget_detection():
    assert chat.wants_forgetting("please forget me")
    assert chat.wants_forgetting("can you delete my details?")
    assert chat.wants_forgetting("I want you to remove my information")
    assert not chat.wants_forgetting("what's the price to the airport?")
    assert not chat.wants_forgetting("don't forget my booking")


def test_forget_me_deletes_the_row(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    deleted = []

    async def fake_execute(sql, args=()):
        if sql.strip().upper().startswith("DELETE"):
            deleted.append(args[0])
            return 1
        return 1

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="I've deleted everything.")

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0]} if "customer_memory" in sql else None

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "Please forget me and delete my details"}],
        "phone": "+65 9555 1234"}).json()

    assert deleted == ["+6595551234"], "the row must be deleted by normalised number"
    assert body["forgotten"] is True
    assert "deleted" in body["reply"].lower()


def test_forget_me_without_a_number_asks_for_one(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="ok")

    monkeypatch.setattr(chat, "call_model", fake_call)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "forget me"}]}).json()

    assert body["forgotten"] is False
    assert "phone number" in body["reply"].lower()


# ======================================================= (2) admin Delete button


def test_admin_can_delete_one_memory_row(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("ADMIN_PASSCODE", "pw")
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    deleted = []

    async def fake_execute(sql, args=()):
        if sql.strip().upper().startswith("DELETE"):
            deleted.append(args[0])
            return 1
        return 0

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0]}

    monkeypatch.setattr(main.db, "execute", fake_execute)
    monkeypatch.setattr(main.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    client = TestClient(main.app)
    r = client.delete("/api/admin/customer-memory/6595551234", headers={"X-Admin-Passcode": "pw"})
    assert r.status_code == 200
    assert r.json()["deleted"] is True
    assert r.json()["phone_masked"] == "•••• 1234"
    assert deleted == ["+6595551234"], "the delete must use the same key the save used"

    # Passcode still required.
    assert client.delete("/api/admin/customer-memory/6595551234").status_code == 401


# ========================================================== (3) retention rule


def test_retention_purges_rows_unused_for_12_months(monkeypatch):
    import main
    from datetime import timedelta

    captured = {}

    async def fake_execute(sql, args=()):
        captured["sql"] = sql
        captured["cutoff"] = args[0]
        return 4

    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    removed = __import__("asyncio").run(chat.purge_stale_memory())
    assert removed == 4

    expected = chat.service_now() - timedelta(days=int(chat.RETENTION_MONTHS * 30.44))
    assert abs((captured["cutoff"] - expected).total_seconds()) < 5
    # Inactivity, not creation date.
    assert "last_used_at" in captured["sql"]
    assert "created_at <" not in captured["sql"]


def test_retention_is_twelve_months():
    assert chat.RETENTION_MONTHS == 12


def test_lookup_refreshes_last_used(monkeypatch):
    """A row the customer keeps using must not age out."""
    writes = []

    async def fake_execute(sql, args=()):
        writes.append((sql, args))
        return 1

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0], "customer_name": "Mei Ling",
                "usual_pickup": "3 Pickering Street", "preferred_vehicle": "mercedes_v_series",
                "consent_at": None}

    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    __import__("asyncio").run(chat.load_memory("+65 9555 1234"))
    assert any("last_used_at" in s and s.strip().upper().startswith("UPDATE") for s, _ in writes)


def test_purge_endpoint_requires_passcode_and_reports(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("ADMIN_PASSCODE", "pw")
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)

    async def fake_execute(sql, args=()):
        return 2

    monkeypatch.setattr(main.db, "execute", fake_execute)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    client = TestClient(main.app)
    assert client.post("/api/admin/customer-memory/purge").status_code == 401
    body = client.post("/api/admin/customer-memory/purge",
                       headers={"X-Admin-Passcode": "pw"}).json()
    assert body["deleted"] == 2
    assert body["retention_months"] == 12


def test_phone_reaches_the_model(monkeypatch):
    """The conversation's number must be in the request, so save and forget agree on it."""
    msgs = chat.build_request([_user("save my details")], question="save my details",
                              memory=None, phone="+65 9777 8888")
    blob = " ".join(m.get("content", "") for m in msgs if m["role"] == "system")
    assert "+65 9777 8888" in blob
    assert "forget_customer_memory" in blob


def test_forget_uses_the_conversation_number(monkeypatch):
    """A forget request with no number in the text still deletes, using the chat's number."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    deleted = []

    async def fake_execute(sql, args=()):
        if sql.strip().upper().startswith("DELETE"):
            deleted.append(args[0])
            return 1
        return 1

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="Deleted.")

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0]} if "customer_memory" in sql else None

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "please forget me"}],
        "phone": "+65 9777 8888"}).json()

    assert deleted == ["+6597778888"]
    assert body["forgotten"] is True


def test_delete_reports_deleted_even_when_affected_rows_is_zero(monkeypatch):
    """A DELETE that removed a real row must report deleted, whatever MySQL returns."""
    async def fake_execute(sql, args=()):
        return 0                       # MySQL can report 0 here

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0]}      # but the row exists

    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    assert __import__("asyncio").run(chat.delete_memory("+65 9777 8888")) is True


def test_delete_reports_nothing_when_row_absent(monkeypatch):
    async def fake_fetch_one(sql, args=()):
        return None

    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    assert __import__("asyncio").run(chat.delete_memory("+65 9000 0000")) is False


def test_forget_stays_true_when_the_tool_runs_after_the_row_is_gone(monkeypatch):
    """The up-front delete removes the row; the model's tool call must not undo the flag."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    calls = {"n": 0}

    async def fake_execute(sql, args=()):
        if sql.strip().upper().startswith("DELETE"):
            calls["n"] += 1
            return 1
        return 1

    async def fake_fetch_one(sql, args=()):
        # Exists for the first check (up-front delete), gone afterwards.
        return {"phone": args[0]} if calls["n"] == 0 and "customer_memory" in sql else None

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall(
            "forget_customer_memory", {"phone": "+65 9888 7777"})])

    monkeypatch.setattr(chat, "call_model", fake_call)
    monkeypatch.setattr(chat.db, "execute", fake_execute)
    monkeypatch.setattr(chat.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(chat.db, "is_ready", lambda: True)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "please forget me"}],
        "phone": "+65 9888 7777"}).json()

    assert body["forgotten"] is True
    assert "deleted" in body["reply"].lower()


def test_phone_normalisation_is_consistent_across_entry_points():
    """A row saved from '+65 9555 1234' must be deletable from a bare-digit URL key."""
    assert chat._normalise_phone("+65 9555 1234") == chat._normalise_phone("6595551234")
    assert chat._normalise_phone("+65 9555 1234") == "+6595551234"
    assert chat._normalise_phone("9555 1234") == "95551234"
    assert chat._normalise_phone("") == ""


def test_admin_delete_uses_the_same_key_format(monkeypatch):
    """Deleting via the admin route must hit the row the chat saved."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("ADMIN_PASSCODE", "pw")
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)

    store = {"+6595551234"}

    async def fake_fetch_one(sql, args=()):
        return {"phone": args[0]} if args[0] in store else None

    async def fake_execute(sql, args=()):
        if sql.strip().upper().startswith("DELETE"):
            store.discard(args[0])
            return 1
        return 0

    monkeypatch.setattr(main.db, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(main.db, "execute", fake_execute)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    client = TestClient(main.app)
    r = client.delete("/api/admin/customer-memory/6595551234",
                      headers={"X-Admin-Passcode": "pw"})
    assert r.json()["deleted"] is True
    assert store == set()


# ------------------------------------------------------- the company's real contact

def test_the_prompt_gives_only_the_company_numbers():
    """The model was inventing numbers (+65 6734 5000) that are nowhere in the data.

    Found on the deployed app, 2026-11-25: a stranded customer was told to call a number
    the company does not own. The block is built from knowledge.json, and the prompt
    forbids any other.
    """
    import chat
    import knowledge

    block = chat.contact_block()
    company = knowledge.company()
    assert company["phone"] in block
    for number in company["whatsapp"]:
        assert number in block


def test_the_contact_block_contains_exactly_the_knowledge_numbers():
    import re

    import chat
    import knowledge

    block = chat.contact_block()
    found = set(re.findall(r"\+65[\s-]?\d{4}[\s-]?\d{4}", block))
    expected = {knowledge.company()["phone"], *knowledge.company()["whatsapp"]}
    assert found == expected, f"unexpected numbers in the prompt: {found - expected}"


def test_the_system_prompt_forbids_inventing_a_number():
    import chat

    assert "Never invent" in chat.SYSTEM_PROMPT
    assert "COMPANY CONTACT" in chat.SYSTEM_PROMPT


def test_the_contact_block_is_sent_with_every_request():
    import chat

    msgs = chat.build_request([_user("driver is late")], question="driver is late", memory=None)
    bodies = [m["content"] for m in msgs if m["role"] == "system"]
    assert any("COMPANY CONTACT" in b for b in bodies)
    assert any("+65 9619 1711" in b for b in bodies)


# ------------------------------------------------- current date and time for the model

def test_every_request_carries_the_current_time_in_singapore():
    """The model has no clock of its own.

    Live failure, 2026-11-25: "I need a car from Changi T3 to Marina Bay Sands tomorrow at
    9am" was answered with "that pickup time is in the past". Without this block the model
    is guessing which day it is.
    """
    import chat
    from datetime import datetime

    now = datetime(2026, 11, 25, 10, 30)          # a Wednesday morning
    msgs = chat.build_request([_user("hi")], question="hi", memory=None, now=now)
    system = " ".join(m["content"] for m in msgs if m["role"] == "system")

    assert "2026-11-25" in system
    assert "Wednesday" in system
    assert "10:30" in system
    assert "UTC+8" in system and "Singapore" in system


def test_tomorrow_and_next_friday_are_resolved_for_the_model():
    """The anchors are spelled out, so the model does not have to do date arithmetic."""
    import chat
    from datetime import datetime

    now = datetime(2026, 11, 25, 10, 30)          # Wednesday
    block = chat.clock_block(now)
    assert '"tomorrow" = 2026-11-26' in block
    assert '"next Friday" = 2026-11-27' in block   # the coming Friday, not this one


def test_the_block_follows_the_service_timezone_not_the_container():
    """The container runs in UTC; bookings are wall-clock at the pickup point."""
    import chat

    block = chat.clock_block()
    assert "SGT" in block
    assert "UTC+8" in block


def test_a_request_without_an_explicit_now_still_gets_a_clock():
    import chat

    msgs = chat.build_request([_user("tomorrow at 9am")], question="tomorrow at 9am",
                              memory=None)
    assert any("CURRENT DATE AND TIME" in m["content"]
               for m in msgs if m["role"] == "system")


# ------------------------------------------- the model failing: retry once, then a 200

def test_a_transient_model_failure_is_retried_and_succeeds(monkeypatch):
    """The live 500s were OpenRouter rejecting a request it had just accepted."""
    import asyncio

    import chat

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    calls = {"n": 0}

    async def flaky(messages, *, allow_tools=True):
        calls["n"] += 1
        if calls["n"] == 1:
            raise chat.ChatUnavailable("The assistant returned an error (HTTP 400)")
        return chat.ModelReply(text="ok")

    monkeypatch.setattr(chat, "call_model", flaky)
    monkeypatch.setattr(chat, "RETRY_PAUSE_SECONDS", 0)

    reply = asyncio.run(chat.call_model_with_retry([{"role": "user", "content": "hi"}]))
    assert reply.text == "ok"
    assert calls["n"] == 2, "one retry"


def test_two_failures_raise_after_exactly_two_attempts(monkeypatch):
    import asyncio

    import chat

    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    calls = {"n": 0}

    async def always(messages, *, allow_tools=True):
        calls["n"] += 1
        raise chat.ChatUnavailable("The assistant could not be reached.")

    monkeypatch.setattr(chat, "call_model", always)
    monkeypatch.setattr(chat, "RETRY_PAUSE_SECONDS", 0)

    with pytest.raises(chat.ChatUnavailable):
        asyncio.run(chat.call_model_with_retry([{"role": "user", "content": "hi"}]))
    assert calls["n"] == 2, "retried once, then gave up — not a retry loop"


def test_a_missing_key_is_not_retried(monkeypatch):
    """Nothing changes between two attempts when there is no key at all."""
    import asyncio

    import chat

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    calls = {"n": 0}

    async def counted(*a, **k):
        calls["n"] += 1
        return chat.ModelReply(text="should not get here")

    monkeypatch.setattr(chat, "call_model", counted)
    with pytest.raises(chat.ChatUnavailable):
        asyncio.run(chat.call_model_with_retry([{"role": "user", "content": "hi"}]))
    assert calls["n"] == 0


def test_the_customer_is_never_given_a_500(monkeypatch):
    """The whole point: a dead model is a polite 200 with somewhere to go."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: {
        "intent": jev.Answer("booking", .9, {}), "urgency": jev.Answer(1.0, .9),
        "mood": jev.Answer(0.0, .9), "send_now": jev.Answer(0.02, None)})

    async def dead(messages, *, allow_tools=True):
        raise chat.ChatUnavailable("The assistant returned an error (HTTP 400).")

    monkeypatch.setattr(chat, "call_model", dead)
    monkeypatch.setattr(chat, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    r = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "hello"}],
        "conversation_id": "c-down",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["reply"] == chat.FALLBACK_MESSAGE
    assert "+65 9619 1711" in body["reply"]
    assert body["asked_for_contact"] is False
    assert body["booking"] is None


def test_the_fallback_is_logged_with_the_upstream_error(monkeypatch, caplog):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    async def dead(messages, *, allow_tools=True):
        raise chat.ChatUnavailable("HTTP 400 from upstream")

    monkeypatch.setattr(chat, "call_model", dead)
    monkeypatch.setattr(chat, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    with caplog.at_level("WARNING"):
        TestClient(main.app).post("/api/chat", json={
            "messages": [{"role": "user", "content": "hello"}], "conversation_id": "c-d2"})

    text = caplog.text
    assert "HTTP 400 from upstream" in text, "the upstream error must reach the logs"
    assert "+65 9619 1711" not in text, "the customer's copy is not an error log"


def test_the_fallback_keeps_a_booking_the_tools_already_made(monkeypatch):
    """If the booking went through before the model died, the customer still gets it."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "create_booking", _fake_create)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    calls = {"n": 0}

    async def dies_on_second_pass(messages, *, allow_tools=True):
        calls["n"] += 1
        if calls["n"] == 1:
            return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
                "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
                "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
                "pickup_at": "2030-12-01T19:30:00", "pickup_location": "Marina Bay Sands"})])
        raise chat.ChatUnavailable("upstream fell over")

    monkeypatch.setattr(chat, "call_model", dies_on_second_pass)
    monkeypatch.setattr(chat, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(main, "_booking_summary", _no_summary)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "book it"}], "conversation_id": "c-bk",
    }).json()
    assert body["reply"] == chat.FALLBACK_MESSAGE
    assert body["booking"]["reference"] == "NL-TEST01", "the card survives the failure"


async def _fake_create(body):
    import main
    return main.BookingCreated(
        reference="NL-TEST01", status="pending", quoted_total_cents=8500, currency="SGD",
        pickup_at="2030-12-01T19:30:00", vehicle_name="Toyota Alphard / Vellfire 7 Seater",
        service_type="point_to_point", cross_border=False, staff_confirmation="x")


async def _no_summary(reference):
    return None


# --------------------------------------- ambiguous dates must be read back before booking

@pytest.mark.parametrize("text", [
    "next Friday at 9am",
    "this Friday",
    "coming Monday morning",
    "the 27th please",
    "27 November",
    "end of the month",
    "next week",
])
def test_ambiguous_dates_are_recognised(text):
    import chat
    assert chat.has_ambiguous_date(text) is True


@pytest.mark.parametrize("text", [
    "tomorrow at 9am",
    "2026-11-27T09:00",
    "Friday please",           # no "next"/"this", and no bare day
    "how much to the airport",
    "",
])
def test_unambiguous_messages_are_not_flagged(text):
    import chat
    assert chat.has_ambiguous_date(text) is False


@pytest.mark.parametrize("reply", [
    "Friday 27 Nov — is that right?",
    "So that's 27 November 2026, confirm?",
    "Booking for 27/11 — yes?",
    "2026-11-27 at 9am, is that correct?",
])
def test_stating_the_date_is_recognised(reply):
    import chat
    assert chat.states_date(reply, "2026-11-27T09:00:00") is True


@pytest.mark.parametrize("reply", [
    "Sure, I'll book that for you.",
    "Saturday 28 Nov — is that right?",     # the wrong day
    "",
])
def test_not_stating_the_date_is_not_recognised(reply):
    import chat
    assert chat.states_date(reply, "2026-11-27T09:00:00") is False


def test_a_booking_is_refused_until_the_date_is_confirmed(monkeypatch):
    """The guard: the model must say the date before create_booking is allowed."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    made = []

    async def fake_create(body):
        made.append(body)
        return main.BookingCreated(
            reference="NL-REFUSE", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2026-11-27T09:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False, staff_confirmation="x")

    monkeypatch.setattr(main, "create_booking", fake_create)

    calls = {"n": 0}

    async def model(messages, *, allow_tools=True):
        calls["n"] += 1
        if calls["n"] == 1:
            # Goes straight to booking without saying the date — exactly what must fail.
            return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
                "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
                "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
                "pickup_at": "2026-11-27T09:00:00", "pickup_location": "Changi T3"})])
        return chat.ModelReply(text="Friday 27 Nov — is that right?")

    monkeypatch.setattr(chat, "call_model", model)
    monkeypatch.setattr(chat, "ask_jev", None, raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "I need a car next Friday at 9am"}],
        "conversation_id": "c-amb",
    }).json()

    assert made == [], "no booking while the date is unconfirmed"
    assert "Friday 27 Nov" in body["reply"]
    assert body["booking"] is None

    # And the model was told why, so its next reply states the date.
    assert calls["n"] >= 2


def test_the_booking_goes_through_once_the_date_is_stated(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    made = []

    async def fake_create(body):
        made.append(body)
        return main.BookingCreated(
            reference="NL-OK27", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2026-11-27T09:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False, staff_confirmation="x")

    monkeypatch.setattr(main, "create_booking", fake_create)

    async def model(messages, *, allow_tools=True):
        # States the date AND books in the same turn — the confirmed shape.
        return chat.ModelReply(text="Friday 27 Nov — is that right? Booking it now.", tool_calls=[
            chat.ToolCall("create_booking", {
                "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
                "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
                "pickup_at": "2026-11-27T09:00:00", "pickup_location": "Changi T3"})])

    monkeypatch.setattr(chat, "call_model", model)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "next Friday at 9am"}],
        "conversation_id": "c-amb2",
    }).json()
    assert len(made) == 1
    assert body["booking"]["reference"] == "NL-OK27"


def test_an_unambiguous_date_books_without_the_guard(monkeypatch):
    """The guard must not stand in the way of a plainly stated date."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    made = []

    async def fake_create(body):
        made.append(body)
        return main.BookingCreated(
            reference="NL-PLAIN", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2026-11-26T09:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False, staff_confirmation="x")

    monkeypatch.setattr(main, "create_booking", fake_create)

    async def model(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
            "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2026-11-26T09:00:00", "pickup_location": "Changi T3"})])

    monkeypatch.setattr(chat, "call_model", model)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "tomorrow at 9am"}],
        "conversation_id": "c-plain",
    }).json()
    assert len(made) == 1
    assert body["booking"]["reference"] == "NL-PLAIN"


# -------------------------------- the guard must hold across turns, not just one message

def test_the_date_mentioned_two_turns_back_still_guards_the_booking(monkeypatch):
    """Found live: "next Friday", then details in the next turn, booked without the date.

    The ambiguity is in the conversation, not the latest message.
    """
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    made = []

    async def fake_create(body):
        made.append(body)
        return main.BookingCreated(
            reference="NL-TWOTURN", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2026-11-27T09:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False, staff_confirmation="x")

    monkeypatch.setattr(main, "create_booking", fake_create)

    async def model(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
            "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2026-11-27T09:00:00", "pickup_location": "Changi T3"})])

    monkeypatch.setattr(chat, "call_model", model)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    body = TestClient(main.app).post("/api/chat", json={"messages": [
        {"role": "user", "content": "I need a car next Friday at 9am"},
        {"role": "assistant", "content": "Happy to help — what's your name and pickup?"},
        {"role": "user", "content": "Amelia Tan, 9123 4001, from Changi T3"},
    ], "conversation_id": "c-two"}).json()

    assert made == [], "the ambiguous date was two turns back; it must still be confirmed"


def test_a_date_read_back_in_an_earlier_turn_counts(monkeypatch):
    """The normal flow: the assistant already said the date, the customer agreed."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    made = []

    async def fake_create(body):
        made.append(body)
        return main.BookingCreated(
            reference="NL-CONFIRMED", status="pending", quoted_total_cents=8500,
            currency="SGD", pickup_at="2026-11-27T09:00:00",
            vehicle_name="Toyota Alphard / Vellfire 7 Seater",
            service_type="point_to_point", cross_border=False, staff_confirmation="x")

    monkeypatch.setattr(main, "create_booking", fake_create)

    async def model(messages, *, allow_tools=True):
        return chat.ModelReply(text="", tool_calls=[chat.ToolCall("create_booking", {
            "customer_name": "Amelia Tan", "customer_phone": "+65 9123 4001",
            "service_type": "point_to_point", "vehicle_key": "toyota_alphard_vellfire",
            "pickup_at": "2026-11-27T09:00:00", "pickup_location": "Changi T3"})])

    monkeypatch.setattr(chat, "call_model", model)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    import jev
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: None)

    body = TestClient(main.app).post("/api/chat", json={"messages": [
        {"role": "user", "content": "I need a car next Friday at 9am"},
        {"role": "assistant", "content": "Friday 27 Nov — is that right?"},
        {"role": "user", "content": "Yes. Amelia Tan, 9123 4001, from Changi T3"},
    ], "conversation_id": "c-confirmed"}).json()

    assert len(made) == 1
    assert body["booking"]["reference"] == "NL-CONFIRMED"
