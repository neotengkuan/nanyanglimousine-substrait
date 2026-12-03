"""3 Dec 2026: Amazon SES SMTP wins over Gmail when its settings are present."""
from __future__ import annotations

import os
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import notify  # noqa: E402

SES = {"MAIL_SMTP_USER": "AKIAEXAMPLE", "MAIL_SMTP_PASSWORD": "ses-secret",
       "MAIL_FROM": "bookings@nanyanglimousine.com",
       "MAIL_REPLY_TO": "nanyanglimousine@gmail.com"}
GMAIL = {"GMAIL_USER": "neotengkuan@gmail.com", "GMAIL_APP_PASSWORD": "gmail-secret"}


def _env(monkeypatch, values):
    for k in [*SES, *GMAIL, "OWNER_EMAIL", "MAIL_SMTP_HOST", "MAIL_SMTP_PORT"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in values.items():
        monkeypatch.setenv(k, v)


class FakeSMTP:
    calls: list = []

    def __init__(self, host, port, timeout):
        FakeSMTP.calls.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        FakeSMTP.calls.append(("login", user, password))

    def send_message(self, m):
        FakeSMTP.calls.append(("send", m["From"], m["Reply-To"]))


def test_gmail_when_only_gmail(monkeypatch):
    _env(monkeypatch, GMAIL)
    assert notify.provider() == "gmail"
    assert notify.config() == ("neotengkuan@gmail.com", "gmail-secret", "neotengkuan@gmail.com")


def test_ses_wins_and_owner_alerts_still_reach_the_gmail_inbox(monkeypatch):
    _env(monkeypatch, {**GMAIL, **SES})
    assert notify.provider() == "ses"
    sender, password, owner = notify.config()
    assert sender == "Nanyang Limousine <bookings@nanyanglimousine.com>" and password == "ses-secret" and owner == "neotengkuan@gmail.com"


def test_ses_send_logs_in_with_the_smtp_user_and_sets_reply_to(monkeypatch):
    _env(monkeypatch, SES)
    FakeSMTP.calls = []
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTP)
    m = EmailMessage()
    m["From"] = notify.config()[0]
    m["To"] = "p@example.com"
    m.set_content("x")
    notify._send(*notify.config()[:2], m)
    assert FakeSMTP.calls[0] == ("connect", "email-smtp.us-east-1.amazonaws.com", 465)
    assert FakeSMTP.calls[1] == ("login", "AKIAEXAMPLE", "ses-secret")
    assert FakeSMTP.calls[2] == ("send", "Nanyang Limousine <bookings@nanyanglimousine.com>", "nanyanglimousine@gmail.com")


def test_nothing_configured(monkeypatch):
    _env(monkeypatch, {})
    assert notify.config() is None and notify.provider() == "none"
