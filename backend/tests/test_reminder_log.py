"""The reminder record: once-only claiming, and the state a case inherits.

A reminder now happens before its case exists, so this table carries both the "have we
sent it?" lock and the outcome the case shows staff.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import reminder_log  # noqa: E402

NOW = datetime(2026, 11, 25, 18, 0)


@pytest.mark.asyncio
async def test_the_first_claim_wins_and_the_second_does_not(monkeypatch):
    """Two overlapping runs send once between them."""
    seen = set()

    async def fake_execute(sql, args=()):
        assert "INSERT INTO booking_reminders" in sql
        key = (args[0], args[1])
        if key in seen:
            return 0            # the ON DUPLICATE KEY no-op
        seen.add(key)
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    assert await reminder_log.claim(12, "ack", NOW) is True
    assert await reminder_log.claim(12, "ack", NOW) is False


@pytest.mark.asyncio
async def test_the_claim_is_an_insert_not_a_read_then_write(monkeypatch):
    """The primary key is the lock; a SELECT-then-INSERT would race."""
    captured = {}

    async def fake_execute(sql, args=()):
        captured["sql"] = " ".join(sql.split())
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    await reminder_log.claim(12, "ack", NOW)
    assert captured["sql"].startswith("INSERT INTO booking_reminders")
    assert "ON DUPLICATE KEY UPDATE" in captured["sql"]


@pytest.mark.asyncio
async def test_two_kinds_are_independent(monkeypatch):
    seen = set()

    async def fake_execute(sql, args=()):
        key = (args[0], args[1])
        if key in seen:
            return 0
        seen.add(key)
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    assert await reminder_log.claim(12, "ack", NOW) is True
    assert await reminder_log.claim(12, "arrival", NOW) is True


@pytest.mark.asyncio
async def test_the_outcome_is_recorded(monkeypatch):
    seen = {}

    async def fake_execute(sql, args=()):
        seen["sql"] = " ".join(sql.split())
        seen["args"] = args
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    await reminder_log.record(12, "ack", reminder_log.STATE_FAILED, "connection refused")
    assert "UPDATE booking_reminders SET state = %s, error = %s" in seen["sql"]
    assert seen["args"][0] == "failed"


@pytest.mark.asyncio
async def test_an_unknown_state_is_recorded_as_failed(monkeypatch):
    seen = {}

    async def fake_execute(sql, args=()):
        seen["args"] = args
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    await reminder_log.record(12, "ack", "banana", None)
    assert seen["args"][0] == "failed", "never leave a state nobody can interpret"


@pytest.mark.asyncio
async def test_a_recording_failure_never_raises(monkeypatch):
    async def boom(sql, args=()):
        raise RuntimeError("database down")

    monkeypatch.setattr(reminder_log.db, "execute", boom)
    await reminder_log.record(12, "ack", "sent", None)   # must not raise


@pytest.mark.asyncio
async def test_the_error_is_truncated_to_fit_the_column(monkeypatch):
    seen = {}

    async def fake_execute(sql, args=()):
        seen["args"] = args
        return 1

    monkeypatch.setattr(reminder_log.db, "execute", fake_execute)
    await reminder_log.record(12, "ack", "failed", "x" * 5000)
    assert len(seen["args"][1]) <= 300


@pytest.mark.asyncio
async def test_a_case_inherits_the_last_failure(monkeypatch):
    async def fake_one(sql, args=()):
        return {"state": "failed", "error": "connection refused"}

    monkeypatch.setattr(reminder_log.db, "fetch_one", fake_one)
    assert await reminder_log.latest_error(12) == ("failed", "connection refused")


@pytest.mark.asyncio
async def test_with_no_failure_there_is_nothing_to_inherit(monkeypatch):
    async def fake_one(sql, args=()):
        return None

    monkeypatch.setattr(reminder_log.db, "fetch_one", fake_one)
    assert await reminder_log.latest_error(12) is None
