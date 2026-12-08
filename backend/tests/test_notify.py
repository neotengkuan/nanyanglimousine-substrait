"""The owner email: configuration, redaction, and that it never endangers the case.

The audit's sharpest point applies here: a failing SMTP whose message embeds the
credentials is exactly how a secret reaches a screen staff read. That is tested.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import notify  # noqa: E402

RED = {
    "id": 5, "light": "RED", "origin": "check", "booking_reference": "NL-ABC123",
    "contact": "+65 9123 4001", "reason": "staff now: no driver acknowledgement",
    "message": "NL-ABC123 picks up in 12 min",
}


@pytest.fixture
def recorded(monkeypatch):
    states = []

    async def fake_set(case_id, state, error):
        states.append((case_id, state, error))

    monkeypatch.setattr(notify.cases, "set_notify", fake_set)
    return states


class FakeSMTP:
    sent = []
    fail_with: Exception | None = None

    def __init__(self, host, port, timeout=None):
        FakeSMTP.attempt = (host, port, timeout)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, owner, password):
        self.owner, self.password = owner, password

    def send_message(self, message):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        FakeSMTP.sent.append(message)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent = []
    FakeSMTP.fail_with = None
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


# ------------------------------------------------------------------- config

def test_without_config_it_records_skipped_and_connects_nowhere(monkeypatch, recorded, smtp):
    monkeypatch.delenv("GMAIL_USER", raising=False)
    monkeypatch.delenv("OWNER_EMAIL", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)

    import asyncio
    asyncio.run(notify.notify_red(RED))
    assert recorded == [(5, "skipped", None)]
    assert FakeSMTP.sent == []


def test_half_configuration_counts_as_unconfigured(monkeypatch, recorded, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)

    import asyncio
    asyncio.run(notify.notify_red(RED))
    assert recorded[0][1] == "skipped"


def test_non_red_cases_are_not_emailed(monkeypatch, recorded, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret")

    import asyncio
    asyncio.run(notify.notify_red({**RED, "light": "AMBER"}))
    assert recorded == []
    assert FakeSMTP.sent == []


# --------------------------------------------------------------------- send

def test_a_configured_red_case_is_sent(monkeypatch, recorded, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "app-password")

    import asyncio
    asyncio.run(notify.notify_red(RED))

    assert recorded == [(5, "sent", None)]
    (message,) = FakeSMTP.sent
    assert message["To"] == "owner@example.sg"
    assert "NL-ABC123" in message["Subject"]
    body = message.get_content()
    assert "NL-ABC123" in body and "12 min" in body
    assert FakeSMTP.attempt[0] == "smtp.gmail.com"
    assert FakeSMTP.attempt[1] == 465


def test_a_failing_send_records_failed_and_the_case_is_untouched(monkeypatch, recorded, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "app-password")
    smtp.fail_with = OSError("connection refused")

    import asyncio
    asyncio.run(notify.notify_red(RED))

    case_id, state, error = recorded[0]
    assert (case_id, state) == (5, "failed")
    assert "connection refused" in error


def test_the_app_password_never_reaches_the_stored_error(monkeypatch, recorded, smtp):
    """A password echoed in an SMTP error must be scrubbed before staff can read it."""
    password = "abcd efgh ijkl mnop"
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", password)
    smtp.fail_with = RuntimeError(f"535 auth failed for password {password}")

    import asyncio
    asyncio.run(notify.notify_red(RED))

    case_id, state, error = recorded[0]
    assert state == "failed"
    assert password not in error
    assert "***" in error


def test_the_error_is_truncated_to_fit_the_column(monkeypatch, recorded, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "p")
    smtp.fail_with = RuntimeError("x" * 5000)

    import asyncio
    asyncio.run(notify.notify_red(RED))
    assert len(recorded[0][2]) <= 300


def test_a_failure_to_record_the_state_does_not_escape(monkeypatch, smtp):
    monkeypatch.setenv("GMAIL_USER", "sender@gmail.com")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.sg")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "p")

    async def boom(case_id, state, error):
        raise RuntimeError("database down")

    monkeypatch.setattr(notify.cases, "set_notify", boom)
    import asyncio
    asyncio.run(notify.notify_red(RED))   # must not raise


# --------------------------------------------------------------- in the app

def test_creating_a_manual_red_case_emails_the_owner(monkeypatch):
    """The manual route calls the notifier before returning the case."""
    from fastapi.testclient import TestClient
    import cases
    import jev
    import main
    import notify as notify_mod

    monkeypatch.setattr(main, "ADMIN_PASSCODE", "pw", raising=False)
    monkeypatch.setattr(main.db, "is_ready", lambda: True)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: {
        "intent": jev.Answer("complaint", .9, {"complaint": .9}),
        "urgency": jev.Answer(4.0, .9),
        "mood": jev.Answer(2.0, .9),
        "send_now": jev.Answer(0.05, None),
    })

    row = {
        "id": 21, "origin": "phone", "contact": "x", "message": "driver never came",
        "booking_reference": None, "conversation_id": None, "intent": "complaint",
        "urgency": 4.0, "mood": 2.0, "send_now": 0.05, "light": "RED", "reason": "staff now",
        "status": "new", "resolved_at": None, "created_at": "2026-11-25T09:00:00",
        "updated_at": "2026-11-25T09:00:00", "notify_state": None, "notify_error": None,
    }

    async def fake_create(**kwargs):
        return 21

    async def fake_get(case_id):
        return row

    emailed = []

    async def fake_notify(case):
        emailed.append(case["id"])

    monkeypatch.setattr(cases, "create_case", fake_create)
    monkeypatch.setattr(cases, "get_case", fake_get)
    monkeypatch.setattr(notify_mod, "notify_red", fake_notify)

    r = TestClient(main.app).post(
        "/api/admin/cases", headers={"X-Admin-Passcode": "pw"},
        json={"origin": "phone", "contact": "x", "message": "driver never came"},
    )
    assert r.status_code == 201
    assert emailed == [21]

def test_redaction_masks_the_password_and_its_trailing_fragment():
    import notify

    password = "abcd efgh ijkl mnop"
    assert notify._redact(f"auth failed for {password}", password) == "auth failed for ***"
    # A library that echoes a truncated credential: the tail is a prefix of the secret.
    assert notify._redact("auth said 'abcd efgh'", password) == "auth said '***'"
    # Ordinary text is left alone.
    assert notify._redact("connection refused", password) == "connection refused"


def test_redaction_truncates_after_masking_not_before():
    """A secret sitting across the cut must not survive as a fragment."""
    import notify

    password = "abcd efgh ijkl mnop"
    out = notify._redact("x" * 290 + password, password)
    assert "abcd" not in out
    assert len(out) <= 300


def test_addresses_go_out_in_small_letters():
    """8 Dec 2026: SES refused Darrenneotk@gmail.com although darrenneotk@gmail.com is verified."""
    import notify
    assert notify.plain_address(" Darrenneotk@Gmail.com ") == "darrenneotk@gmail.com"
    assert notify.plain_address("A@x.com, B@y.com") == "a@x.com,b@y.com"


def test_port_587_uses_starttls(monkeypatch):
    """8 Dec 2026: DreamHost mail (smtp.dreamhost.com:587, STARTTLS) as the sender after SES."""
    import smtplib
    from email.message import EmailMessage
    import notify
    calls = []

    class Fake:
        def __init__(self, host, port, timeout=None): calls.append(("open", host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): calls.append("starttls")
        def login(self, u, p): calls.append("login")
        def send_message(self, m): calls.append(("to", m["To"]))

    monkeypatch.setattr(smtplib, "SMTP", Fake)
    for k, v in {"MAIL_SMTP_HOST": "smtp.dreamhost.com", "MAIL_SMTP_PORT": "587", "MAIL_SMTP_USER": "bookings@x.com",
                 "MAIL_SMTP_PASSWORD": "pw", "MAIL_FROM": "bookings@x.com"}.items():
        monkeypatch.setenv(k, v)
    m = EmailMessage(); m["To"] = "A@B.com"; m.set_content("hi")
    notify._send("bookings@x.com", "pw", m)
    assert calls == [("open", "smtp.dreamhost.com", 587), "starttls", "login", ("to", "a@b.com")]
