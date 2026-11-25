"""Tests for the triage adapter, and for the rule that there is only ONE copy of the rules.

Nothing here reaches the network: `jev.ask_jev` is replaced with canned answers that look
exactly like the script's own `Answer` objects.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import jev  # noqa: E402
import triage  # noqa: E402


def answers(intent="booking", urgency=1.0, mood=0.0, send_now=0.02,
            intent_conf=0.95, urgency_conf=0.9, mood_conf=0.9, p_complaint=0.02):
    """The same shape `jev.ask_jev` returns."""
    return {
        "intent": jev.Answer(intent, intent_conf, {"complaint": p_complaint}),
        "urgency": jev.Answer(urgency, urgency_conf),
        "mood": jev.Answer(mood, mood_conf),
        "send_now": jev.Answer(send_now, None),
    }


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")


# ------------------------------------------------------- the rules are imported

def test_classify_is_the_script_function_not_a_copy():
    assert jev.classify is jev.limo_jev.classify
    assert jev.ask_jev is jev.limo_jev.ask_jev


def test_thresholds_come_from_the_script():
    assert jev.limo_jev.RED_URGENCY == 3.5
    assert jev.limo_jev.RED_MOOD == 1.5
    assert jev.limo_jev.MIN_CONFIDENCE == 0.70


# The literal text of the script's numeric thresholds. Tokens are compared as source
# text, so a docstring saying "gemini-3.5-flash" or a comment explaining a retry is not
# an offender — only a number in code is.
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
_LITERAL = re.compile(r"(?<![\d.])(?:3\.5|1\.5|0\.70|0\.80|0\.30)(?![\d])")


def _restated_thresholds(path: Path) -> list[tuple[int, str]]:
    """Lines of `path` that use a threshold as a NUMBER in code.

    Parsed with `tokenize`, so strings (including multi-line docstrings) and comments are
    skipped rather than pattern-stripped by hand.
    """
    import io
    import tokenize

    source = path.read_text(encoding="utf-8")
    by_line: dict[int, list[str]] = {}
    skip = {tokenize.STRING, tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type in skip or tok.type == tokenize.ENCODING:
            continue
        by_line.setdefault(tok.start[0], []).append(tok.string)

    hits = []
    original = source.splitlines()
    for line_no, tokens in sorted(by_line.items()):
        if _LITERAL.search(" ".join(tokens)):
            hits.append((line_no, original[line_no - 1].strip()))
    return hits


def test_the_threshold_check_catches_a_restatement(tmp_path):
    """A guard that cannot fail is not a guard: prove it fires on the shapes that matter."""
    for line in ("RED_URGENCY = 3.5", "return urgency >= 0.80", "if conf < 0.70:", "x = 0.30"):
        sample = tmp_path / "probe.py"
        sample.write_text(line + "\n", encoding="utf-8")
        assert _restated_thresholds(sample), f"missed: {line}"
    # …and does not fire on text that merely contains the digits.
    for line in ('DEFAULT_MODEL = "google/gemini-3.5-flash-lite"', "# retries add 1.5 s"):
        sample = tmp_path / "probe.py"
        sample.write_text(line + "\n", encoding="utf-8")
        assert not _restated_thresholds(sample), f"false positive: {line}"


def test_no_backend_module_restates_a_triage_threshold():
    """A second copy of these is how two rule sets appear and drift apart."""
    backend = Path(__file__).resolve().parent.parent
    offenders = []
    for path in backend.glob("*.py"):
        for line_no, line in _restated_thresholds(path):
            offenders.append(f"{path.name}:{line_no}: {line}")
    assert not offenders, "triage thresholds belong in scripts/limo_jev.py only:\n" + "\n".join(offenders)


# ------------------------------------------------------------- available triage

def test_a_real_answer_passes_through_classify(monkeypatch, key):
    """The light and reason must be exactly what the script decides — not re-derived."""
    canned = answers(intent="complaint", urgency=4.0, mood=2.0, p_complaint=0.9)

    def fake(key_, message, previous=None, draft=False, timeout=60.0):
        return canned

    monkeypatch.setattr(jev, "ask_jev", fake)
    got = triage.triage("司机迟到40分钟了，再不来我就投诉！")
    expected_light, expected_reason = jev.classify(canned, False)

    assert got.available is True
    assert got.light == expected_light == "RED"
    assert got.reason == expected_reason
    assert got.intent == "complaint" and got.urgency == 4.0 and got.mood == 2.0
    assert got.send_now == 0.02


def test_the_previous_message_reaches_the_script(monkeypatch, key):
    seen = {}

    def fake(key_, message, previous=None, draft=False, timeout=60.0):
        seen.update(message=message, previous=previous)
        return answers()

    monkeypatch.setattr(jev, "ask_jev", fake)
    triage.triage("Yes please send it", previous_assistant_message="Shall I send it?")
    assert seen == {"message": "Yes please send it", "previous": "Shall I send it?"}


def test_the_draft_flag_is_decided_after_the_answers_not_asked_for(monkeypatch, key):
    """ask() is draft-blind so it can run alongside the chat model; decide() applies it.

    The same answers must give a different light with and without a draft — that is the
    whole reason the decision was split off from the request.
    """
    seen = {}

    def fake(key_, message, previous=None, draft=False, timeout=60.0):
        seen["draft_sent"] = draft
        return answers(send_now=0.92)   # a confident "send it"

    monkeypatch.setattr(jev, "ask_jev", fake)
    canned = triage.ask("send")

    assert seen["draft_sent"] is False, "the request must not pre-judge the draft"
    assert triage.decide(canned, booking_draft_complete=False).light == "AMBER"
    assert triage.decide(canned, booking_draft_complete=True).light == "GREEN"


def test_the_timeout_is_per_attempt_and_is_passed_on(monkeypatch, key):
    seen = {}

    def fake(key_, message, previous=None, draft=False, timeout=60.0):
        seen["timeout"] = timeout
        return answers()

    monkeypatch.setattr(jev, "ask_jev", fake)
    triage.triage("hi", timeout=8)
    assert seen["timeout"] == 8


# ----------------------------------------------------------- unavailable triage

def test_missing_key_is_unavailable_without_calling_jev(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    called = {"n": 0}
    monkeypatch.setattr(jev, "ask_jev", lambda *a, **k: called.__setitem__("n", called["n"] + 1))

    got = triage.triage("anything")
    assert (got.light, got.reason, got.available) == ("AMBER", "triage unavailable", False)
    assert called["n"] == 0, "no key means no request to waste"


def test_a_jev_error_is_unavailable(monkeypatch, key):
    def boom(*a, **k):
        raise jev.JevError("HTTP 500 from Jev")

    monkeypatch.setattr(jev, "ask_jev", boom)
    got = triage.triage("anything")
    assert (got.light, got.reason, got.available) == ("AMBER", "triage unavailable", False)
    assert got.intent is None and got.urgency is None


def test_an_unexpected_error_is_also_unavailable(monkeypatch, key):
    """A shape change upstream must not surface as a traceback in a web request."""

    def boom(*a, **k):
        raise KeyError("answers")

    monkeypatch.setattr(jev, "ask_jev", boom)
    assert triage.triage("anything").available is False


def test_the_reason_is_exactly_the_contract_string():
    assert triage.UNAVAILABLE_REASON == "triage unavailable"


def test_configured_reports_the_key_without_leaking_it(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "super-secret")
    assert triage.is_configured() is True
    assert triage.api_key() == "super-secret"
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    assert triage.is_configured() is False