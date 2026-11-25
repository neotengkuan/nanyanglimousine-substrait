"""Regression: a slow Jev must not hold the event loop.

Two properties, both about the same blocking call:

1. **The event loop is not held.** `scripts/limo_jev.py` calls Jev with `urllib`, which
   blocks. On the loop, one slow Jev made every *other* request wait for it (measured: a
   5 s Jev produced a 5 s reply on an unrelated request). It runs in
   `starlette.concurrency.run_in_threadpool`.

2. **The reply waits for the overlap, not the sum.** Since 2026-11-25 the reply depends
   on whether a contactless case was raised, so the turn must wait for Jev — but the Jev
   call starts *alongside* the chat model. A turn therefore costs about
   max(jev, chat), not jev + chat, and concurrent turns must still be served in
   parallel because nothing is blocking the loop.

This test starts the app in a real uvicorn subprocess: `TestClient` serialises and runs
background work inline, and is the wrong instrument for a timing property.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
SLOW_SECONDS = 2.0
# The stub model sleeps as long as the stub triage, so a serialised implementation would
# take 2 × SLOW_SECONDS and the overlap assertion can tell them apart.
SLOW_MODEL_SECONDS = 2.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    port = _free_port()
    env = {
        **os.environ,
        "SLOW_JEVA_SECONDS": str(SLOW_SECONDS),
        "SLOW_MODEL_SECONDS": str(SLOW_MODEL_SECONDS),
        "PYTHONPATH": f"{HERE / 'apps'}:{BACKEND}",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "slow_jev_app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(HERE / "apps"), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("the test app did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _post(base: str, index: int, out: list) -> None:
    body = json.dumps({
        "messages": [{"role": "user", "content": f"message {index}"}],
        "conversation_id": f"latency-{index}",
    }).encode()
    request = urllib.request.Request(
        base + "/api/chat", data=body, headers={"Content-Type": "application/json"}
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()
        out.append((time.perf_counter() - started, response.status))


def test_a_slow_triage_is_overlapped_not_added(server):
    """A turn costs about the slower of the two calls, not their sum.

    The test app's model and triage each sleep SLOW_SECONDS, so a correct implementation
    answers in roughly SLOW_SECONDS (they overlap). Run one after the other — the shape the
    first version had when the reply began to depend on triage — the turn takes about
    2 × SLOW_SECONDS, which the ceiling below catches. It cannot catch a reply that skipped triage entirely: the end-to-end
    tests in test_cases_chat.py assert the case is actually written.
    """
    results: list[tuple[float, int]] = []
    started = time.perf_counter()
    threads = [threading.Thread(target=_post, args=(server, i, results)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    wall = time.perf_counter() - started

    assert len(results) == 4, "every request answered"
    assert all(status == 200 for _, status in results)

    slowest = max(elapsed for elapsed, _ in results)
    assert slowest < SLOW_SECONDS * 1.7, (
        f"a turn took {slowest:.2f}s while Jev slept {SLOW_SECONDS}s — the triage is not "
        f"overlapping the model, or is running more than once"
    )
    # Four concurrent turns, each needing a SLOW_SECONDS triage: served together, the
    # whole batch costs about one triage, not four.
    assert wall < SLOW_SECONDS * 3, (
        f"four concurrent turns took {wall:.2f}s — the blocking Jev call is back on the "
        f"event loop, serialising requests"
    )