"""One adapter around Jev, for everything that needs a traffic light.

The rules are not here. `scripts/limo_jev.py` owns the four questions, every threshold and
`classify()`; this module only asks it, and turns the answer (or the failure) into one
small value the rest of the app can store.

The important distinction is `available`:

  * available  — Jev answered and `classify()` decided the light.
  * unavailable — the key is unset, or the call failed. The light is AMBER with the reason
    `triage unavailable`, but that is a *fallback*, not a judgement.

What an unavailable triage *means* is the caller's decision, and the two callers differ on
purpose (see the request of 2026-11-25):

  * chat saves nothing — an unconfigured triage would otherwise turn every message into a
    case, and a case whose light is a guess is worse than no case;
  * acknowledgement feedback and the New case form save the AMBER case, because a human
    asked for it to be looked at.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import jev

UNAVAILABLE_REASON = "triage unavailable"

# Per attempt, and the script retries once, so the real ceiling is 2 * timeout + 1.5 s.
# The browser-facing paths use a small value so a slow Jev cannot outlast the proxy's
# read timeout; the chat path runs in the background and can afford more.
DEFAULT_TIMEOUT = 20.0
BROWSER_TIMEOUT = 8.0


@dataclass(frozen=True)
class Triage:
    light: str                 # RED | AMBER | GREEN
    reason: str
    available: bool            # did Jev actually answer?
    intent: str | None = None
    urgency: float | None = None
    mood: float | None = None
    send_now: float | None = None


def _unavailable() -> Triage:
    return Triage(light="AMBER", reason=UNAVAILABLE_REASON, available=False)


def api_key() -> str:
    return (os.getenv(jev.API_KEY_ENV) or "").strip()


def is_configured() -> bool:
    return bool(api_key())


def triage(
    message: str,
    *,
    previous_assistant_message: str | None = None,
    booking_draft_complete: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> Triage:
    """Classify one message. Never raises: a failure is an unavailable Triage."""
    key = api_key()
    if not key:
        return _unavailable()

    try:
        answers = jev.ask_jev(
            key,
            message,
            previous_assistant_message,
            booking_draft_complete,
            timeout=timeout,
        )
        light, reason = jev.classify(answers, booking_draft_complete)
    except jev.JevError:
        return _unavailable()
    except Exception:          # noqa: BLE001 — a malformed answer is still "unavailable"
        # ask_jev normalises the API's failure modes into JevError, but a shape change on
        # their side can surface as anything. The caller must never see a traceback for
        # what is, from its point of view, "no triage".
        return _unavailable()

    def value(name: str) -> Any:
        answer = answers.get(name)
        return None if answer is None else answer.value

    return Triage(
        light=light,
        reason=reason,
        available=True,
        intent=str(value("intent")) if value("intent") is not None else None,
        urgency=float(value("urgency")) if value("urgency") is not None else None,
        mood=float(value("mood")) if value("mood") is not None else None,
        send_now=float(value("send_now")) if value("send_now") is not None else None,
    )