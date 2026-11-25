"""Tests for the case table's data layer (no database: db is stubbed).

The shape that matters here is the SQL the layer emits — the queue order, the dedupe
insert, and the retention cutoff — because those are the parts a stubbed driver cannot
execute but a deploy will.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import cases  # noqa: E402


class FakeCursor:
    """Records statements; serves `lastrowid` and an affected-row count."""

    def __init__(self, affected: int = 1):
        self.affected = affected
        self.lastrowid = 7
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql, args=()):
        self.executed.append((" ".join(sql.split()), args))
        return self.affected


class FakePool:
    def __init__(self, cursor):
        self._cursor = cursor

    def __call__(self):
        cursor = self._cursor

        class Ctx:
            async def __aenter__(self):
                return cursor

            async def __aexit__(self, *exc):
                return False

        return Ctx()


@pytest.fixture
def cursor(monkeypatch):
    cur = FakeCursor()
    monkeypatch.setattr(cases.db, "cursor", FakePool(cur))
    return cur


# ------------------------------------------------------------------ create_case

@pytest.mark.asyncio
async def test_create_case_returns_the_new_id(cursor):
    new_id = await cases.create_case(
        origin="chat", message="driver isn't here", light="RED",
        reason="staff now: urgency 4.0 >= 3.5",
    )
    assert new_id == 7
    sql, args = cursor.executed[0]
    assert "INSERT INTO cases" in sql
    assert "'new'" in sql, "every new case starts in the new state"
    assert args[0] == "chat" and args[10] == "RED", "origin and light in the insert"


@pytest.mark.asyncio
async def test_repeat_with_the_same_open_key_returns_none(cursor):
    """A replayed chat message or a repeated check must not add a second case."""
    cursor.affected = 0           # ON DUPLICATE KEY UPDATE id = id
    assert await cases.create_case(
        origin="check", message="NL-ABC123", light="RED", reason="missing acknowledgement",
        open_key="check:12:missing-ack",
    ) is None


@pytest.mark.asyncio
async def test_create_case_rejects_values_outside_the_contract(cursor):
    for kwargs in (
        {"origin": "sms", "light": "RED"},
        {"origin": "chat", "light": "ORANGE"},
    ):
        with pytest.raises(ValueError):
            await cases.create_case(message="x", reason="r", **kwargs)
    assert cursor.executed == [], "nothing is sent for a value the table cannot hold"


# ------------------------------------------------------------------ queue order

@pytest.mark.asyncio
async def test_the_queue_is_red_then_amber_then_green_newest_first(monkeypatch):
    seen = {}

    async def fake_all(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        return []

    monkeypatch.setattr(cases.db, "fetch_all", fake_all)
    await cases.list_cases()

    order = seen["sql"].split("ORDER BY", 1)[1]
    assert order.index("'RED' THEN 0") < order.index("'AMBER' THEN 1") < order.index("ELSE 2")
    assert "created_at DESC" in order
    assert order.index("created_at DESC") < order.index("id DESC"), "ties need a total order"


@pytest.mark.asyncio
async def test_status_change_does_not_reorder(monkeypatch):
    """Ordering is by light and created_at only — nothing about status."""
    seen = {}

    async def fake_all(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        return []

    monkeypatch.setattr(cases.db, "fetch_all", fake_all)
    await cases.list_cases("resolved")
    assert "status = %s" in seen["sql"]
    assert "status" not in seen["sql"].split("ORDER BY", 1)[1]


def test_the_default_view_is_open_work():
    where, args = cases.status_filter(None)
    assert where == "status IN (%s, %s)" and args == ("new", "in_progress")
    assert cases.status_filter("open") == (where, args)


def test_resolved_and_all_filters():
    assert cases.status_filter("all") == ("1 = 1", ())
    assert cases.status_filter("resolved") == ("status = %s", ("resolved",))
    with pytest.raises(ValueError):
        cases.status_filter("archived")


# ------------------------------------------------------------------ status + retention

@pytest.mark.asyncio
async def test_resolving_stamps_the_time_and_moving_back_clears_it(monkeypatch):
    executed: list[tuple[str, tuple]] = []

    async def fake_one(sql, args=()):
        return {"id": 1}

    async def fake_exec(sql, args=()):
        executed.append((" ".join(sql.split()), args))
        return 1

    monkeypatch.setattr(cases.db, "fetch_one", fake_one)
    monkeypatch.setattr(cases.db, "execute", fake_exec)
    monkeypatch.setattr(cases, "get_case", lambda case_id: _coro({"id": case_id, "status": "x"}))

    await cases.set_status(1, "resolved")
    assert "resolved_at = %s" in executed[0][0]
    assert isinstance(executed[0][1][1], datetime), "resolve time is stamped, not left to the DB"

    await cases.set_status(1, "in_progress")
    assert "resolved_at = NULL" in executed[1][0]


@pytest.mark.asyncio
async def test_moving_back_never_touches_the_dedupe_key(monkeypatch):
    executed: list[str] = []

    async def fake_one(sql, args=()):
        return {"id": 1}

    async def fake_exec(sql, args=()):
        executed.append(" ".join(sql.split()))
        return 1

    monkeypatch.setattr(cases.db, "fetch_one", fake_one)
    monkeypatch.setattr(cases.db, "execute", fake_exec)
    monkeypatch.setattr(cases, "get_case", lambda case_id: _coro({"id": case_id}))

    for status in cases.STATUSES:
        await cases.set_status(1, status)
    assert all("open_key" not in sql for sql in executed), (
        "clearing open_key would let a resolved case be raised again in the same window"
    )


@pytest.mark.asyncio
async def test_unknown_case_is_reported_not_silently_created(monkeypatch):
    async def fake_one(sql, args=()):
        return None

    monkeypatch.setattr(cases.db, "fetch_one", fake_one)
    assert await cases.set_status(999, "resolved") is None


@pytest.mark.asyncio
async def test_retention_deletes_resolved_rows_ninety_days_old(monkeypatch):
    seen = {}
    now = datetime(2026, 11, 25, 10, 0, 0)

    async def fake_exec(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        seen["args"] = args
        return 3

    monkeypatch.setattr(cases.db, "execute", fake_exec)
    monkeypatch.setattr(cases.chat, "service_now", lambda: now)

    assert await cases.prune_resolved() == 3
    assert seen["sql"] == "DELETE FROM cases WHERE status = 'resolved' AND resolved_at < %s"
    assert seen["args"][0] == datetime(2026, 8, 27, 10, 0, 0), "exactly 90 days back"


def test_case_row_numbers_are_json_safe():
    row = {
        "id": 1, "origin": "chat", "contact": None, "message": "hi",
        "booking_reference": None, "conversation_id": None, "intent": "complaint",
        "urgency": "4.0", "mood": "2.0", "send_now": "0.06", "light": "RED",
        "reason": "staff now", "status": "new", "resolved_at": None,
        "created_at": datetime(2026, 11, 25, 9, 0), "updated_at": datetime(2026, 11, 25, 9, 0),
    }
    out = cases._row(row)
    assert out["urgency"] == 4.0 and out["send_now"] == 0.06
    assert out["created_at"] == "2026-11-25T09:00:00"
    assert out["resolved_at"] is None


async def _coro(value):
    return value

@pytest.mark.asyncio
async def test_a_contact_update_only_ever_fills(monkeypatch):
    """A later message with nothing in it must not wipe what an earlier one told us."""
    executed = []

    async def fake_exec(sql, args=()):
        executed.append((" ".join(sql.split()), args))
        return 1

    monkeypatch.setattr(cases.db, "execute", fake_exec)
    monkeypatch.setattr(cases, "get_case", lambda cid: _coro({"id": cid}))

    await cases.set_contact(5, None, None)
    sql, _args = executed[0]
    assert "COALESCE" in sql, "a NULL argument leaves the stored value alone"
    assert "booking_reference" not in sql, "no reference given, none written"


@pytest.mark.asyncio
async def test_a_contact_update_can_link_the_booking(monkeypatch):
    executed = []

    async def fake_exec(sql, args=()):
        executed.append((" ".join(sql.split()), args))
        return 1

    monkeypatch.setattr(cases.db, "execute", fake_exec)
    monkeypatch.setattr(cases, "get_case", lambda cid: _coro({"id": cid}))

    await cases.set_contact(5, "+6591234567", "NL-ABC123")
    sql, args = executed[0]
    assert "contact = COALESCE(%s, contact)" in sql
    assert "booking_reference = COALESCE(%s, booking_reference)" in sql
    assert args == ("+6591234567", "NL-ABC123", 5)


@pytest.mark.asyncio
async def test_the_conversations_open_case_excludes_resolved_ones(monkeypatch):
    """Staff closed it; a new detail must not quietly reopen it."""
    seen = {}

    async def fake_one(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        seen["args"] = args
        return None

    monkeypatch.setattr(cases.db, "fetch_one", fake_one)
    assert await cases.open_case_for_conversation("c-1") is None
    assert "status <> 'resolved'" in seen["sql"]
    assert "origin = 'chat'" in seen["sql"]
    assert seen["args"] == ("c-1",)


@pytest.mark.asyncio
async def test_no_conversation_means_no_lookup(monkeypatch):
    called = {"n": 0}

    async def fake_one(sql, args=()):
        called["n"] += 1
        return None

    monkeypatch.setattr(cases.db, "fetch_one", fake_one)
    assert await cases.open_case_for_conversation("") is None
    assert called["n"] == 0
