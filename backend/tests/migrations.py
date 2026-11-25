"""Read Flyway migrations as executable-shape checks, without a database.

This box has no MySQL (see the preview notes), and the real DDL only runs on a deploy
against OceanBase. What *can* be checked here is the shape that has broken deploys
before:

  * OceanBase rejects a multi-clause ALTER, so each statement must be one logical change.
  * Nothing in this schema uses foreign keys, and the shared cluster is not the place to
    start.
  * A migration whose comments are mistaken for SQL, or whose statements are not
    separated, fails at deploy time rather than here.

Deliberately a small hand parser, not a SQL engine: it only needs to be right about the
shapes this repo writes.
"""
from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent.parent / "resources" / "db" / "migration"


def statements(sql: str) -> list[str]:
    """Split a migration into statements, dropping `--` comment lines first."""
    body = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    return [s.strip() for s in body.split(";") if s.strip()]


def migration(name: str) -> list[str]:
    return statements((MIGRATIONS / name).read_text(encoding="utf-8"))


def _version(path: Path) -> int:
    """The number in V<n>__name.sql. Sorted numerically: "V10" comes after "V9", not
    after "V1" (a plain sort of the filenames puts it there, which the gap test caught)."""
    return int(path.name[1:].split("__")[0])


def all_migrations() -> dict[str, list[str]]:
    return {
        p.name: statements(p.read_text(encoding="utf-8"))
        for p in sorted(MIGRATIONS.glob("V*.sql"), key=_version)
    }


def assert_oceanbase_safe(name: str) -> list[str]:
    """Assert one migration is safe for the shared OceanBase cluster; return its statements."""
    stmts = migration(name)
    assert stmts, f"{name} has no statements"
    for stmt in stmts:
        upper = stmt.upper()
        assert not re.search(r"\bFOREIGN\s+KEY\b", upper), f"{name}: foreign keys are not used"
        assert not re.search(r"\bREFERENCES\b", upper), f"{name}: foreign keys are not used"
        # One table per statement is the point of the split.
        assert upper.count("ALTER TABLE") <= 1, f"{name}: combined statement"
        if upper.startswith("ALTER TABLE"):
            assert stmt.count(",") == 0, (
                f"{name}: OceanBase rejects a multi-clause ALTER: {stmt[:80]}"
            )
    return stmts


def table_body(stmts: list[str], table: str) -> str:
    """The column list of `CREATE TABLE <table>` from a migration's statements."""
    for stmt in stmts:
        match = re.match(
            rf"CREATE\s+TABLE\s+{table}\s*\((.*)\)\s*DEFAULT\s+CHARSET", stmt, re.I | re.S
        )
        if match:
            return match.group(1)
    raise AssertionError(f"no CREATE TABLE {table} found")