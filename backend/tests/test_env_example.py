"""`backend/.env.example` is a contract with the portal: it pre-creates these entries.

A duplicate name silently shadows another, and a secret that is not marked `# secret` is
created as a plain readable value. Both are cheap to get wrong in an editor.
"""
from __future__ import annotations

import re
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env.example"


def entries() -> list[tuple[str, bool]]:
    """(NAME, is_secret) for every assignment line, ignoring comments and blanks."""
    found = []
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        name, rest = line.split("=", 1)
        found.append((name.strip(), "# secret" in rest))
    return found


def test_names_are_unique():
    names = [n for n, _ in entries()]
    assert len(names) == len(set(names)), f"duplicate names: {names}"


def test_platform_variables_are_not_declared():
    names = {n for n, _ in entries()}
    assert "DATABASE_URL" not in names and "JWT_SECRET" not in names


def test_the_case_queue_secrets_are_declared_and_marked_secret():
    by_name = dict(entries())
    for name in ("TYPESAFE_API_KEY", "GMAIL_USER", "GMAIL_APP_PASSWORD", "CHECK_TOKEN"):
        assert name in by_name, f"{name} must reach the portal"
        assert by_name[name] is True, f"{name} must be marked '# secret'"


def test_the_geometry_is_valid():
    """`NAME=value`, optionally followed by a comment — anything else the portal mangles."""
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        assert re.match(r"^[A-Z][A-Z0-9_]*(=[^\s#]*(\s+#.*)?)\s*$", line), f"odd line: {line!r}"