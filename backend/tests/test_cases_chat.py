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


def answers(intent="booking", urgency=1.0, mood=0.0, send_now=0.02):
    return {
        "intent": jev.Answer(intent, 0.95, {"complaint": 0.02}),
        "urgency": jev.Answer(urgency, 0.9),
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
async def test_amber_is_stored(monkeypatch, stored):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    # A confident "send" with nothing to send is the script's AMBER (its test 6).
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: answers(send_now=0.92))
    assert await cases_chat.record("发送", conversation_id="c-9") == 1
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


def test_the_handler_only_schedules_triage():
    """No `await`, no call: the reply cannot be waiting on Jev. Asserted on the AST."""
    tree = ast.parse(Path(_chat_handler().__code__.co_filename).read_text(encoding="utf-8"))
    handler = next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == _chat_handler().__name__
    )
    # Find names called directly inside the handler (not as an argument to add_task).
    direct = []
    for node in ast.walk(handler):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            direct.append(node.func.attr)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            direct.append(node.func.id)

    assert "add_task" in direct, "triage must be scheduled on BackgroundTasks"
    assert "record" not in direct, "triage.record must be handed to add_task, never called"
    assert "triage" not in direct and "ask_jev" not in direct


def test_triage_is_scheduled_exactly_once():
    """One add_task for the case queue; a second call would double every case."""
    tree = ast.parse(Path(_chat_handler().__code__.co_filename).read_text(encoding="utf-8"))
    handler = next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == _chat_handler().__name__
    )

    scheduled = [
        node for node in ast.walk(handler)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_task"
        and node.args
        and isinstance(node.args[0], ast.Attribute)
        and node.args[0].attr == "record"
    ]
    assert len(scheduled) == 1, f"expected exactly one triage task, found {len(scheduled)}"


# ---------------------------------------------------------------- end to end

def test_chat_reply_is_unchanged_by_triage(monkeypatch, model):
    """The same turn with and without triage produces the same reply text."""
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

    client = TestClient(main.app)
    body = {"messages": [{"role": "user", "content": "driver isn't here"}], "conversation_id": "c-1"}
    r = client.post("/api/chat", json=body)
    assert r.status_code == 200
    assert r.json()["reply"] == "Thanks — where are you headed?"
    assert len(written) == 1, "the background task ran, inline under TestClient"

    # Same request with triage unable to reach Jev: identical reply, nothing stored.
    written.clear()

    def boom(*a, **k):
        raise jev.JevError("down")

    monkeypatch.setattr(jev, "ask_jev", boom)
    r2 = client.post("/api/chat", json=body)
    assert r2.status_code == 200
    assert r2.json()["reply"] == r.json()["reply"]
    assert written == []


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
    r = TestClient(main.app).post("/api/chat", json={"messages": [{"role": "user", "content": "help"}]})
    assert r.status_code == 200
    assert written[0]["conversation_id"] is None
    assert written[0]["open_key"] is None