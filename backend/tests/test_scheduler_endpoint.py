"""The scheduler's run-check endpoint: auth, body tolerance, and the stored run time.

EventBridge is not a person, so it cannot hold the admin passcode. This endpoint has its
own secret and must refuse correctly when that secret is absent or wrong, and must not be
fussy about the envelope EventBridge posts.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

TOKEN = "s3cret-check-token"


@pytest.fixture
def env(monkeypatch):
    """A client with the check and the state store stubbed, so the endpoint is under test."""
    from fastapi.testclient import TestClient
    import cases
    import checks
    import main
    import state

    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setattr(main, "CHECK_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)

    calls = {"run": 0, "raise": False, "stamped": [], "base_url": None}

    async def fake_run(now=None, base_url=None):
        calls["run"] += 1
        calls["base_url"] = base_url
        if calls["raise"]:
            raise RuntimeError("database hiccup")
        return {"created": 1, "reminded": 2, "ran_at": "2026-11-25T09:00:00"}

    async def fake_prune(days=cases.RETENTION_DAYS):
        return 0

    async def fake_stamp(key, at=None):
        calls["stamped"].append(key)
        return "2026-11-25T09:00:00"

    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(cases, "prune_resolved", fake_prune)
    monkeypatch.setattr(state, "stamp_now", fake_stamp)
    monkeypatch.setattr(main, "_now_local", lambda: datetime(2026, 11, 25, 9, 0))

    return TestClient(main.app), calls


# ------------------------------------------------------------------------ auth

def test_a_correct_token_runs_the_check(env):
    client, calls = env
    r = client.post("/api/cases/run-check", headers={"X-Check-Token": TOKEN})
    assert r.status_code == 200
    assert r.json() == {"created": 1, "pruned": 0, "ran_at": "2026-11-25T09:00:00",
                        "reminded": 2}
    assert calls["run"] == 1


def test_a_wrong_token_is_a_401_and_runs_nothing(env):
    client, calls = env
    r = client.post("/api/cases/run-check", headers={"X-Check-Token": "nope"})
    assert r.status_code == 401
    assert calls["run"] == 0


def test_a_missing_token_is_a_401(env):
    client, calls = env
    assert client.post("/api/cases/run-check").status_code == 401
    assert calls["run"] == 0


def test_an_unset_check_token_is_a_503(monkeypatch, env):
    """Unconfigured is a server condition, not a bad credential — 503, not 401."""
    import main

    client, calls = env
    monkeypatch.setattr(main, "CHECK_TOKEN", "", raising=False)
    r = client.post("/api/cases/run-check", headers={"X-Check-Token": ""})
    assert r.status_code == 503
    assert "CHECK_TOKEN" in r.json()["detail"]
    assert calls["run"] == 0, "an unconfigured endpoint runs nothing, even with an empty token"


def test_the_admin_passcode_does_not_open_the_scheduler_endpoint(env):
    """Two different secrets: a person's passcode is not a machine's."""
    client, calls = env
    r = client.post("/api/cases/run-check", headers={"X-Admin-Passcode": "pw"})
    assert r.status_code == 401
    assert calls["run"] == 0


def test_the_error_never_echoes_the_token(env):
    client, _ = env
    body = client.post("/api/cases/run-check", headers={"X-Check-Token": "wrong"}).text
    assert TOKEN not in body


# ------------------------------------------------------------- the request body

def test_an_eventbridge_envelope_in_the_body_is_ignored(env):
    """EventBridge posts its own JSON; refusing it would need a schema per rule."""
    client, calls = env
    envelope = {
        "version": "0", "id": "abc-123", "detail-type": "Scheduled Event",
        "source": "aws.events", "account": "123456789012",
        "time": "2026-11-25T01:00:00Z", "region": "ap-southeast-1",
        "resources": ["arn:aws:events:ap-southeast-1:123:rule/five-minutes"],
        "detail": {},
    }
    r = client.post("/api/cases/run-check", headers={"X-Check-Token": TOKEN}, json=envelope)
    assert r.status_code == 200
    assert calls["run"] == 1


def test_a_body_that_is_not_json_is_still_accepted(env):
    client, calls = env
    r = client.post("/api/cases/run-check", headers={
        "X-Check-Token": TOKEN, "Content-Type": "text/plain"}, content=b"anything at all")
    assert r.status_code == 200
    assert calls["run"] == 1


def test_no_body_at_all_is_accepted(env):
    client, calls = env
    assert client.post("/api/cases/run-check", headers={"X-Check-Token": TOKEN}).status_code == 200


# ------------------------------------------------------------------ the run time

def test_a_run_is_stamped_for_the_page(env):
    client, calls = env
    client.post("/api/cases/run-check", headers={"X-Check-Token": TOKEN})
    assert calls["stamped"] == ["ack_check.last_scheduler_run"]


def test_a_failed_run_is_not_stamped(env):
    client, calls = env
    calls["raise"] = True
    r = client.post("/api/cases/run-check", headers={"X-Check-Token": TOKEN})
    assert r.status_code == 503
    assert calls["stamped"] == [], "a failed run must not claim to have run"


def test_the_queue_reports_the_stored_scheduler_time(monkeypatch, env):
    client, _ = env
    import cases
    import main
    import state

    async def fake_list(status=None):
        return []

    async def fake_time(key):
        return "2026-11-25T03:30:00"

    monkeypatch.setattr(cases, "list_cases", fake_list)
    monkeypatch.setattr(state, "get_time", fake_time)
    monkeypatch.setattr(main, "_last_check_at", None, raising=False)

    body = client.get("/api/admin/cases", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["last_scheduler_run"] == "2026-11-25T03:30:00"
    assert body["scheduler_configured"] is True


def test_the_queue_reports_an_unconfigured_scheduler(monkeypatch, env):
    client, _ = env
    import cases
    import main
    import state

    async def fake_list(status=None):
        return []

    async def no_time(key):
        return None

    monkeypatch.setattr(cases, "list_cases", fake_list)
    monkeypatch.setattr(state, "get_time", no_time)
    monkeypatch.setattr(main, "CHECK_TOKEN", "", raising=False)
    monkeypatch.setattr(main, "_last_check_at", None, raising=False)

    body = client.get("/api/admin/cases", headers={"X-Admin-Passcode": "pw"}).json()
    assert body["scheduler_configured"] is False
    assert body["last_scheduler_run"] is None
