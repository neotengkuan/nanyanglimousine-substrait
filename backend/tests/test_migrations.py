"""Shape tests for the case-queue migrations.

No database here (see `migrations.py`); these assert what would break a deploy on the
shared OceanBase cluster and what the code below depends on existing.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from migrations import all_migrations, assert_oceanbase_safe, migration, table_body

MIGRATIONS = Path(__file__).resolve().parent.parent / "resources" / "db" / "migration"


# ---------------------------------------------------------------- existing files

def test_every_migration_is_oceanbase_safe():
    """Applies to the migrations already deployed too: one clause per statement."""
    for name in all_migrations():
        assert_oceanbase_safe(name)


def test_migrations_are_numbered_without_gaps():
    names = list(all_migrations())
    numbers = [int(name[1:].split("__")[0]) for name in names]
    assert numbers == list(range(1, len(numbers) + 1)), names


# ------------------------------------------------------------------- V5 cases

def test_v5_declares_every_case_column():
    body = table_body(migration("V5__cases.sql"), "cases")
    for column in (
        "origin", "contact", "message", "booking_reference", "conversation_id",
        "intent", "urgency", "mood", "send_now", "light", "reason", "status",
        "created_at", "updated_at", "resolved_at", "open_key",
    ):
        assert column in body, f"cases.{column} is missing"


def test_v5_defaults_match_the_code():
    body = table_body(migration("V5__cases.sql"), "cases")
    assert "status" in body and "DEFAULT 'new'" in body
    # light is required: every case has decided a light by the time it is written.
    assert "light" in body and "NOT NULL" in body.split("light", 1)[1].split("\n")[0]


def test_v5_has_the_dedupe_key_and_queue_indexes():
    sql = "\n".join(migration("V5__cases.sql"))
    assert "UNIQUE KEY uq_cases_open_key (open_key)" in sql
    assert "KEY ix_cases_light_created (light, created_at)" in sql
    assert "KEY ix_cases_status (status)" in sql


def test_v5_message_can_hold_a_long_customer_email():
    """A pasted email body must not silently truncate into a wrong case."""
    body = table_body(migration("V5__cases.sql"), "cases")
    assert "message" in body and "TEXT" in body.split("message", 1)[1].split("\n")[0]


@pytest.mark.parametrize("name", ["V5__cases.sql"])
def test_new_migration_has_a_human_comment(name):
    """The existing migrations explain why, not what; keep that up."""
    text = (MIGRATIONS / name).read_text(encoding="utf-8")
    comments = [line for line in text.splitlines() if line.lstrip().startswith("--")]
    assert len(comments) >= 5, f"{name} needs its rationale written down"