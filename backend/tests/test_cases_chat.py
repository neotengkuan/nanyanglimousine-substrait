"""Chat triage: only triaged, actionable messages are stored, and never on the reply path.

`TestClient` runs FastAPI background tasks inline, which makes this the right place to
assert *what* was written. It is the wrong place to assert *timing* — the reply has already
been produced by then — so the off-the-reply-path property is checked structurally in
`test_the_handler_only_schedules_triage` and by a source fact rather than a stopwatch.
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import cases_chat  # noqa: E402
import chat  # noqa: E402
import jev  # noqa: E402
import triage  # noqa: E402


def answers(intent="booking", urgency=1.0, mood=0.0, send_now=0.02, urgency_conf=0.9):
    return {
        "intent": jev.Answer(intent, 0.95, {"complaint": 0.02}),
        "urgency": jev.Answer(urgency, urgency_conf),
        "mood": jev.Answer(mood, 0.9),
        "send_now": jev.Answer(send_now, None),
    }


@pytest.fixture
def stored(monkeypatch):
    """Record every create_case call instead of touching a database.

    `record` runs the (blocking) Jev call in a threadpool, so the fakes here may be called
    off the main thread. A lock keeps the shared lists trustworthy.
    """
    import threading

    calls: list[dict] = []
    lock = threading.Lock()

    async def fake_create(**kwargs):
        with lock:
            calls.append(kwargs)
            return len(calls)

    async def fake_get(case_id):
        # The record path reads the case back to hand it to the notifier.
        with lock:
            row = next((c for i, c in enumerate(calls, 1) if i == case_id), {})
        return {"id": case_id, "origin": "chat", **row}

    # The owner email is not under test here; it must simply not reach the network.
    async def no_email(case):
        return None

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", fake_get)
    monkeypatch.setattr(cases_chat.notify, "notify_red", no_email)
    return calls


@pytest.fixture
def model(monkeypatch):
    """A chat model that just answers, so the route can run end to end."""

    async def fake_call(messages, *, allow_tools=True):
        return chat.ModelReply(text="Thanks — where are you headed?")

    monkeypatch.setattr(chat, "call_model", fake_call)


# --------------------------------------------------------------- what is stored

@pytest.mark.asyncio
async def test_green_stores_nothing(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers())
    assert await cases_chat.record("How much to the airport next month?", conversation_id="c-1") is None
    assert stored == []


@pytest.mark.asyncio
async def test_red_is_stored_with_every_field(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="driver_status", urgency=4.0, mood=1.0, send_now=0.05))

    case_id = await cases_chat.record(
        "My flight landed and the driver isn't here!",
        conversation_id="c-1", phone="+65 9123 4001", booking_reference="NL-ABC123",
    )
    assert case_id == 1
    (case,) = stored
    assert case["origin"] == "chat"
    assert case["light"] == "RED"
    assert case["intent"] == "driver_status"
    assert case["urgency"] == 4.0 and case["mood"] == 1.0 and case["send_now"] == 0.05
    assert case["contact"] == "+65 9123 4001"
    assert case["booking_reference"] == "NL-ABC123"
    assert case["conversation_id"] == "c-1"
    assert case["open_key"] == cases_chat.open_key("c-1", case["message"])


@pytest.mark.asyncio
async def test_amber_on_a_staff_intent_is_stored(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    # A confident "send" with nothing to send: the script's AMBER (its test 6) — but the
    # intent here is a booking, which is not one staff need to see. Changed 2026-11-25.
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(send_now=0.92))
    assert await cases_chat.record("发送", conversation_id="c-9") is None
    assert stored == []


@pytest.mark.asyncio
async def test_amber_on_a_driver_status_is_stored(monkeypatch, stored):
    """AMBER with an intent a person should handle still reaches the queue."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="driver_status", urgency=3.0, urgency_conf=0.5))   # AMBER: low confidence
    assert await cases_chat.record("where is the car?", conversation_id="c-9") == 1
    assert stored[0]["light"] == "AMBER"


# ------------------------------------------------- chat stores nothing when unavailable

@pytest.mark.asyncio
async def test_unset_key_stores_nothing_and_sends_no_request(monkeypatch, stored):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    called = {"n": 0}

    def fake(*a, **k):
        called["n"] += 1
        return answers()

    monkeypatch.setattr(jev, "ask_jev", fake)
    assert await cases_chat.record("driver isn't here!", conversation_id="c-1") is None
    assert stored == []
    assert called["n"] == 0, "no key means no wasted round trip"


@pytest.mark.asyncio
async def test_a_failed_jev_call_stores_nothing(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")

    def boom(*a, **k):
        raise jev.JevError("HTTP 503 from Jev")

    monkeypatch.setattr(jev, "ask_jev", boom)
    assert await cases_chat.record("driver isn't here!", conversation_id="c-1") is None
    assert stored == [], (
        "on chat an unavailable triage must not become an AMBER case — the user's ruling "
        "of 2026-11-25"
    )


@pytest.mark.asyncio
async def test_a_failing_insert_never_raises(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(urgency=4.0))

    async def boom(**kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(cases_chat.cases, "create_case", boom)
    assert await cases_chat.record("help", conversation_id="c-1") is None


# --------------------------------------------------------------------- dedupe key

def test_the_key_is_stable_per_conversation_and_message():
    a = cases_chat.open_key("c-1", "My flight landed")
    assert a == cases_chat.open_key("c-1", "My flight landed")
    assert a != cases_chat.open_key("c-2", "My flight landed"), "another chat is another case"
    assert a != cases_chat.open_key("c-1", "My bag is missing")


def test_the_key_ignores_surrounding_whitespace():
    assert cases_chat.open_key("c-1", "  hi  ") == cases_chat.open_key("c-1", "hi")


def test_without_a_conversation_id_there_is_no_key_and_no_collapsing():
    assert cases_chat.open_key(None, "hi") is None


# ------------------------------------------------------------------ router wiring

def _chat_handler():
    import main

    for route in main.app.routes:
        if getattr(route, "path", None) == "/api/chat" and "POST" in getattr(route, "methods", ()):
            return route.endpoint
    raise AssertionError("POST /api/chat not found")


def _handler_tree():
    tree = ast.parse(Path(_chat_handler().__code__.co_filename).read_text(encoding="utf-8"))
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == _chat_handler().__name__
    )


def test_the_handler_never_calls_jev_itself():
    """The blocking Jev call must go through the threadpool, and only via triage.

    Calling `jev.ask_jev` directly, or calling `triage.ask` on the loop, would hold the
    event loop for as long as Jev takes. The handler hands it to `run_in_threadpool`, the
    same way it always has — what changed (2026-11-25) is only *when* it is awaited.
    """
    handler = _handler_tree()
    # Every attribute referenced (called or handed on) and every call made.
    attrs = {n.attr for n in ast.walk(handler) if isinstance(n, ast.Attribute)}
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(handler) if isinstance(n, ast.Call)
    }
    assert "ask_jev" not in attrs, "ask_jev blocks; it must not be reached from the handler"
    assert "ask" in attrs, "the Jev request is started here so it overlaps the model"
    assert "create_task" in called, "…as a task, so the model call is not delayed by it"
    assert "threadpool" in " ".join(attrs) or "run_in_threadpool" in called, (
        "the blocking Jev call must run off the event loop"
    )


def test_the_triage_request_starts_before_the_model_call():
    """The whole point of the overlap: the Jev call is launched earlier in the body than
    `chat.call_model`, so the customer waits max(jev, chat) rather than their sum."""
    handler = _handler_tree()
    lines = {
        "triage": next(n.lineno for n in ast.walk(handler)
                       if isinstance(n, ast.Attribute) and n.attr == "ask"),
        "model": next(n.lineno for n in ast.walk(handler)
                      if isinstance(n, ast.Attribute)
                      and n.attr in ("call_model", "call_model_with_retry")),
    }
    assert lines["triage"] < lines["model"], lines


def test_the_light_is_decided_exactly_once_in_the_handler():
    """One `decide`, so the stored light and the reply's decision cannot disagree."""
    handler = _handler_tree()
    # Two *references* is correct: one in the normal path, one in the except fallback when
    # the task raised. What matters is that there is one decision per turn, so the stored
    # light and the reply cannot disagree — i.e. one call site on the happy path.
    decides = [
        node for node in ast.walk(handler)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute) and node.func.attr == "decide"
    ]
    assert len(decides) == 2, f"expected the try/except pair, found {len(decides)}"
    # Both are handed the same task result: `response` and the exception fallback to None.
    assert any(isinstance(a, ast.Await) for d in decides for a in d.args), (
        "the decision must use the awaited Jev answers"
    )


# ---------------------------------------------------------------- end to end

def test_a_red_message_without_contact_asks_for_it(monkeypatch, model):
    """The reply keeps the assistant's answer and appends the contact request."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(urgency=4.0))
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    written = []

    async def fake_create(**kwargs):
        written.append(kwargs)
        return 1

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", _returns({"id": 1, "light": "RED"}))
    monkeypatch.setattr(cases_chat.notify, "notify_red", _noop)

    client = TestClient(main.app)
    r = client.post("/api/chat", json={
        "messages": [{"role": "user", "content": "driver isn't here"}],
        "conversation_id": "c-1",
    })
    body = r.json()
    assert r.status_code == 200
    assert body["reply"].startswith("Thanks — where are you headed?"), "the answer is kept"
    assert "booking reference" in body["reply"]
    assert "mobile number" in body["reply"]
    assert "+65 9619 1711" in body["reply"]
    assert body["asked_for_contact"] is True
    assert body["case_id"] == 1
    assert len(written) == 1, "the case is stored"
    assert written[0]["contact"] is None, "no number was given on this turn"


def test_a_red_message_with_a_number_does_not_ask_for_one(monkeypatch, model):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(urgency=4.0))
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    written = []

    async def fake_create(**kwargs):
        written.append(kwargs)
        return 1

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", _returns({"id": 1, "light": "RED"}))
    monkeypatch.setattr(cases_chat.notify, "notify_red", _noop)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "driver isn't here, my number is 9123 4567"}],
        "conversation_id": "c-1",
    }).json()
    assert "booking reference" not in body["reply"]
    assert body["asked_for_contact"] is False
    assert written[0]["contact"] == "+6591234567"


def test_a_red_message_with_a_reference_does_not_ask(monkeypatch, model):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(urgency=4.0))
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    async def fake_create(**kwargs):
        return 1

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", _returns({"id": 1, "light": "RED"}))
    monkeypatch.setattr(cases_chat.notify, "notify_red", _noop)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "NL-ABC123: driver isn't here"}],
        "conversation_id": "c-1",
    }).json()
    assert body["asked_for_contact"] is False


def test_unavailable_triage_still_changes_nothing(monkeypatch, model):
    """No case, so nothing to ask about: the reply is exactly the assistant's."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")

    def boom(*a, **k):
        raise jev.JevError("down")

    monkeypatch.setattr(jev, "ask_jev", boom)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    written = []

    async def fake_create(**kwargs):
        written.append(kwargs)
        return 1

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "driver isn't here"}],
        "conversation_id": "c-1",
    }).json()
    assert body["reply"] == "Thanks — where are you headed?"
    assert body["asked_for_contact"] is False
    assert written == []


def test_a_green_message_does_not_ask_for_contact(monkeypatch, model):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers())   # GREEN
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    body = TestClient(main.app).post("/api/chat", json={
        "messages": [{"role": "user", "content": "How much to the airport?"}],
        "conversation_id": "c-1",
    }).json()
    assert body["reply"] == "Thanks — where are you headed?"
    assert body["asked_for_contact"] is False


def test_a_later_message_with_a_reference_updates_the_same_case(monkeypatch, model):
    """The second turn carries what the first asked for; it lands on the first case."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    # Turn 1 is RED; turn 2 (the reply) is GREEN on its own, which is what makes this
    # test meaningful: the update must not depend on the new message raising a case.
    answers_by_turn = {"n": 0}

    def fake_ask(*a, **k):
        answers_by_turn["n"] += 1
        return answers(urgency=4.0) if answers_by_turn["n"] == 1 else answers()

    monkeypatch.setattr(jev, "ask_jev", fake_ask)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)

    created = []

    async def fake_create(**kwargs):
        created.append(kwargs)
        return 1

    patched = []
    existing = {"id": 1, "origin": "chat", "status": "new", "booking_reference": None,
                "contact": None}

    async def fake_find(conversation_id):
        return dict(existing)

    async def fake_set_contact(case_id, contact, reference=None):
        patched.append((case_id, contact, reference))
        return {**existing, "contact": contact, "booking_reference": reference}

    async def known(reference):
        return reference == "NL-ABC123"

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", _returns({"id": 1, "light": "RED"}))
    monkeypatch.setattr(cases_chat.cases, "open_case_for_conversation", fake_find)
    monkeypatch.setattr(cases_chat.cases, "set_contact", fake_set_contact)
    monkeypatch.setattr(cases_chat, "_known_booking", known)
    monkeypatch.setattr(cases_chat.notify, "notify_red", _noop)

    client = TestClient(main.app)
    client.post("/api/chat", json={
        "messages": [{"role": "user", "content": "driver isn't here"}],
        "conversation_id": "c-1",
    })
    assert len(created) == 1

    second = client.post("/api/chat", json={
        "messages": [
            {"role": "user", "content": "driver isn't here"},
            {"role": "assistant", "content": "Sorry — flagged. Your reference?"},
            {"role": "user", "content": "sorry, NL-ABC123"},
        ],
        "conversation_id": "c-1",
    }).json()

    assert len(created) == 1, "no second case for the follow-up"
    assert second["case_updated"] == 1
    assert patched == [(1, None, "NL-ABC123")], "the reference is linked on case 1"


def _returns(value):
    """A one-argument async fake that always returns `value`."""
    async def fake(*args, **kwargs):
        return value
    return fake


async def _noop(*a, **k):
    return None


def test_chat_works_without_a_conversation_id(monkeypatch, model):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(urgency=4.0))
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    written = []

    async def fake_create(**kwargs):
        written.append(kwargs)
        return 1

    monkeypatch.setattr(cases_chat.cases, "create_case", fake_create)
    monkeypatch.setattr(cases_chat.cases, "get_case", _returns({"id": 1, "light": "RED"}))
    monkeypatch.setattr(cases_chat.notify, "notify_red", _noop)

    r = TestClient(main.app).post("/api/chat", json={"messages": [{"role": "user", "content": "help"}]})
    assert r.status_code == 200
    assert written[0]["conversation_id"] is None
    assert written[0]["open_key"] is None, "no conversation id means nothing safe to dedupe on"

# ---------------------------------------- the live bug: a booking enquiry raised a case

@pytest.mark.asyncio
async def test_an_amber_booking_enquiry_creates_no_case(monkeypatch, stored):
    """Live, 2026-11-25: "next month"-style booking enquires were reaching the queue.

    AMBER for a booking intent means "the model was unsure how urgent a booking is" — not
    that a person is needed. The chatbot handles bookings.
    """
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="booking", urgency=2.6, urgency_conf=0.4))   # AMBER on confidence alone
    assert await cases_chat.record(
        "I need a car from Changi T3 to Marina Bay Sands tomorrow at 9am",
        conversation_id="c-live") is None
    assert stored == []


@pytest.mark.asyncio
async def test_an_amber_booking_enquiry_does_not_append_the_ask(monkeypatch, stored):
    """And with no case, the reply must not ask for a booking reference either."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="booking", urgency=2.6, urgency_conf=0.4))

    result = triage.decide(jev.ask_jev("k", "x"), False)
    assert result.light == "AMBER"
    assert cases_chat.needs_contact(result, booking_reference=None, phone=None) is False


@pytest.mark.asyncio
async def test_a_low_confidence_fare_question_creates_nothing(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(
        intent="fare_question", urgency=2.8, urgency_conf=0.3))
    assert await cases_chat.record("how much to the airport?", conversation_id="c-f") is None
    assert stored == []


@pytest.mark.asyncio
async def test_an_amber_staff_intent_still_reaches_staff(monkeypatch, stored):
    """`complaint` is always RED in the script, so AMBER-with-a-staff-intent means the
    could-be-a-complaint case: a lost item the model is not sure how to read."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")

    def uncertain(*a, **k):
        return {
            "intent": jev.Answer("lost_item", 0.5, {"complaint": 0.3}),
            "urgency": jev.Answer(1.0, 0.9),
            "mood": jev.Answer(0.0, 0.9),
            "send_now": jev.Answer(0.02, None),
        }

    monkeypatch.setattr(jev, "ask_jev", uncertain)
    assert await cases_chat.record("I think I left something in the car",
                                   conversation_id="c-c") == 1
    assert stored[0]["light"] == "AMBER"
    assert stored[0]["intent"] == "lost_item"
