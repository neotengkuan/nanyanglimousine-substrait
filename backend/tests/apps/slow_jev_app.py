"""A real app whose triage blocks for SLOW_SECONDS, for the latency regression test.

Run under uvicorn (not TestClient): TestClient runs background tasks inline, which hides
exactly the failure this app exists to catch — a blocking Jev call holding the event loop
so that every other request waits behind it.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("OPENROUTER_API_KEY", "x")
os.environ.setdefault("TYPESAFE_API_KEY", "k")

import cases_chat  # noqa: E402
import chat  # noqa: E402
import jev  # noqa: E402
import main  # noqa: E402

SLOW_SECONDS = float(os.environ.get("SLOW_JEVA_SECONDS", "3"))


# The model takes real time too, as the real one does. Both calls sleeping is what makes
# "overlapped" (≈ SLOW_SECONDS) distinguish itself from "serialised" (≈ 2 × SLOW_SECONDS).
async def _fake_call(messages, *, allow_tools=True):
    await asyncio.sleep(float(os.environ.get("SLOW_MODEL_SECONDS", "0")))
    return chat.ModelReply(text="ok")


chat.call_model = _fake_call
main.db.is_ready = lambda: True


async def _fake_create(**kwargs):
    return 1


cases_chat.cases.create_case = _fake_create


def _slow_jev(*args, **kwargs):
    time.sleep(SLOW_SECONDS)
    return {
        "intent": jev.Answer("booking", 0.9, {}),
        "urgency": jev.Answer(1.0, 0.9),
        "mood": jev.Answer(0.0, 0.9),
        "send_now": jev.Answer(0.02, None),
    }


jev.ask_jev = _slow_jev
app = main.app