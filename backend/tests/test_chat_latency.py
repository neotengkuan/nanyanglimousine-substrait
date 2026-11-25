"""Regression: a slow Jev must not hold the event loop, so it cannot delay the chat reply.

Found by measuring rather than by reading: `scripts/limo_jev.py` calls Jev with `urllib`,
which blocks. FastAPI runs an `async def` background task on the event loop, so the first
version of the chat triage made every *other* request wait for the whole Jev call (a 5 s
Jev produced a 5 s reply on an unrelated request). `cases_chat.record` now hands the call
to `starlette.concurrency.run_in_threadpool`.

This test starts the app in a real uvicorn subprocess, because `TestClient` runs
background tasks inline and would pass either way — the wrong instrument for a timing
property.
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


def test_a_slow_triage_does_not_delay_chat_replies(server):
    """Four concurrent turns; every reply must come back long before the triage finishes."""
    results: list[tuple[float, int]] = []
    threads = [threading.Thread(target=_post, args=(server, i, results)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 4, "every request answered"
    assert all(status == 200 for _, status in results)
    worst = max(elapsed for elapsed, _ in results)
    # The triage sleeps SLOW_SECONDS per message; a reply that waited on it could not be
    # this quick. Generous headroom so a loaded CI box does not flap.
    assert worst < SLOW_SECONDS / 2, (
        f"a chat reply waited {worst:.2f}s while Jev slept {SLOW_SECONDS}s — the blocking "
        f"Jev call is back on the event loop"
    )