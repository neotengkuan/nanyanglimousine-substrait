"""The check on queue open and the manual "Run check now" button.

The throttle matters: the page polls every 5 minutes and also fetches the list whenever a
tab changes, and an unthrottled check on every list fetch would re-query the booking table
on every click.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")


@pytest.fixture
def env(monkeypatch):
    """A working admin client with the check and the queue stubbed out."""
    from fastapi.testclient import TestClient
    import cases
    import checks
    import main

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(main, "_last_check_at", None, raising=False)

    state = {"check_calls": 0, "prune_calls": 0, "raise": False, "now": datetime(2026, 11, 25, 9, 0)}

    async def fake_run(now=None, base_url=None):
        state["check_calls"] += 1
        state["base_url"] = base_url
        if state["raise"]:
            raise RuntimeError("database hiccup")
        return {"created": 2, "reminded": 1, "ran_at": "2026-11-25T09:00:00"}

    async def fake_prune(days=cases.RETENTION_DAYS):
        state["prune_calls"] += 1
        return 3

    async def fake_list(status=None):
        return []

    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(cases, "prune_resolved", fake_prune)
    monkeypatch.setattr(cases, "list_cases", fake_list)
    monkeypatch.setattr(main, "_now_local", lambda: state["now"])

    return TestClient(main.app), state, {"X-Admin-Passcode": "pw"}


def test_opening_the_queue_runs_the_check_once(env):
    client, state, headers = env
    body = client.get("/api/admin/cases", headers=headers).json()
    assert state["check_calls"] == 1
    assert state["prune_calls"] == 1, "retention rides with the check"
    assert body["last_check"] == "2026-11-25T09:00:00"


def test_a_second_open_within_a_minute_does_not_check_again(env):
    client, state, headers = env
    client.get("/api/admin/cases", headers=headers)
    client.get("/api/admin/cases", headers=headers)
    assert state["check_calls"] == 1


def test_after_a_minute_the_check_runs_again(env):
    client, state, headers = env
    client.get("/api/admin/cases", headers=headers)
    state["now"] = datetime(2026, 11, 25, 9, 1, 1)
    client.get("/api/admin/cases", headers=headers)
    assert state["check_calls"] == 2


def test_a_failing_check_never_hides_the_queue(env):
    import main

    client, state, headers = env
    state["raise"] = True
    r = client.get("/api/admin/cases", headers=headers)
    assert r.status_code == 200
    assert r.json()["cases"] == []
    assert main._last_check_at is None, "a failed check does not claim to have run"


def test_the_button_reports_what_it_did(env):
    client, state, headers = env
    body = client.post("/api/admin/cases/check", headers=headers).json()
    assert body == {"created": 2, "pruned": 3, "ran_at": "2026-11-25T09:00:00", "reminded": 1}


def test_the_button_bypasses_the_throttle(env):
    """Staff pressing it want it to run, even seconds after the page loaded."""
    client, state, headers = env
    client.get("/api/admin/cases", headers=headers)
    client.post("/api/admin/cases/check", headers=headers)
    assert state["check_calls"] == 2


def test_a_failing_manual_check_is_reported(env):
    client, state, headers = env
    state["raise"] = True
    assert client.post("/api/admin/cases/check", headers=headers).status_code == 503


def test_the_button_needs_the_passcode(env):
    client, _, _ = env
    assert client.post("/api/admin/cases/check").status_code == 401