"""Import `scripts/limo_jev.py` as a module — the one copy of the triage rules.

The script is written to be run from a terminal, and its questions, thresholds and
`classify()` are the authority for what a light means. Rather than copy any of that into
the backend, this shim makes the file importable:

  * in the image, `cicd/Dockerfile.backend` copies it beside `main.py` (`/app`), so it is
    already on the path;
  * in the repo, it lives in `scripts/`, one level above `backend/`.

Nothing here re-implements a rule. If the script's constants change, the app's behaviour
changes with them — which is the point, and why `tests/test_triage.py` fails if a
threshold is ever restated in `backend/`.
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_CANDIDATES = (_HERE, _HERE.parent / "scripts")

_found = [p for p in _CANDIDATES if (p / "limo_jev.py").exists()]
if not _found:
    raise ImportError(
        "limo_jev.py was not found beside backend/ or in scripts/; the case queue cannot "
        "triage without it"
    )
for _path in _found:
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import limo_jev  # noqa: E402  (the import is the point; it must come after the path fix)

# Re-export the names the app uses, so callers import one module and never guess which
# copy is live.
JevError = limo_jev.JevError
Answer = limo_jev.Answer
ask_jev = limo_jev.ask_jev
classify = limo_jev.classify
build_state = limo_jev.build_state
MODEL = limo_jev.MODEL
API_KEY_ENV = limo_jev.API_KEY_ENV

__all__ = [
    "JevError", "Answer", "ask_jev", "classify", "build_state", "MODEL", "API_KEY_ENV",
    "limo_jev",
]