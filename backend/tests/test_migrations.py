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


# ------------------------------------------------------------------- V6 acks

def test_v6_declares_the_acknowledgement_columns():
    body = table_body(migration("V6__booking_acknowledgements.sql"),
                      "booking_acknowledgements")
    for column in ("booking_id", "role", "token", "acknowledged_at", "arrived_at",
                   "feedback", "feedback_light", "created_at"):
        assert column in body, f"booking_acknowledgements.{column} is missing"


def test_v6_token_is_long_enough_to_be_the_credential():
    body = table_body(migration("V6__booking_acknowledgements.sql"),
                      "booking_acknowledgements")
    token_line = body.split("token", 1)[1].split("\n")[0]
    assert "CHAR(43)" in token_line, "43 chars is 32 bytes of base64url"
    assert "NOT NULL" in token_line


def test_v6_is_one_row_per_booking_and_role():
    sql = "\n".join(migration("V6__booking_acknowledgements.sql"))
    assert "UNIQUE KEY uq_ack_token (token)" in sql
    assert "UNIQUE KEY uq_ack_booking_role (booking_id, role)" in sql


def test_v6_arrival_time_is_its_own_nullable_column():
    """Arriving is not acknowledging: it needs a separate fact, not a second light."""
    body = table_body(migration("V6__booking_acknowledgements.sql"),
                      "booking_acknowledgements")
    line = body.split("arrived_at", 1)[1].split("\n")[0]
    assert "DATETIME" in line and "NULL" in line
    assert "DEFAULT" not in line, "arrival must be explicitly recorded, never defaulted"


# ----------------------------------------------------------------- V7 driver phone

def test_v7_adds_a_nullable_driver_phone_in_one_statement():
    (stmt,) = migration("V7__driver_phone.sql")
    assert stmt.upper().startswith("ALTER TABLE BOOKINGS ADD COLUMN DRIVER_PHONE")
    assert "VARCHAR(40)" in stmt and "NULL" in stmt
    assert "," not in stmt, "OceanBase rejects a multi-clause ALTER"


# ------------------------------------------------------------------- V8 notify

def test_v8_adds_the_notification_columns_one_statement_each():
    stmts = migration("V8__case_notify.sql")
    assert len(stmts) == 2, "two single-clause ALTERs, not one combined one"
    assert stmts[0].upper().startswith("ALTER TABLE CASES ADD COLUMN NOTIFY_STATE")
    assert stmts[1].upper().startswith("ALTER TABLE CASES ADD COLUMN NOTIFY_ERROR")
    assert all("," not in s for s in stmts)


# ------------------------------------------------------------------ V9 reminders

def test_v9_adds_the_reminder_columns_one_statement_each():
    stmts = migration("V9__ack_reminders.sql")
    assert len(stmts) == 5
    assert all(s.upper().startswith("ALTER TABLE") for s in stmts)
    assert all("," not in s for s in stmts), "single-clause ALTERs only"
    joined = " ".join(stmts).upper()
    for column in ("DRIVER_EMAIL", "REMINDER_ACK_SENT_AT", "REMINDER_ARRIVAL_SENT_AT",
                   "REMINDER_STATE", "REMINDER_ERROR"):
        assert f"ADD COLUMN {column}" in joined, column


def test_v9_reminder_marks_are_nullable_so_a_booking_waits_for_its_address():
    """A NULL mark means "not sent", which is what lets an address added later still work."""
    stmts = migration("V9__ack_reminders.sql")
    for stmt in stmts:
        if "REMINDER_" in stmt.upper():
            assert "DATETIME NULL" in stmt.upper() or "VARCHAR(20) NULL" in stmt.upper() \
                or "VARCHAR(300) NULL" in stmt.upper()


# ------------------------------------------------------------- V10 / V11

def test_v10_voids_a_token_without_deleting_it():
    """A deleted token cannot explain itself; the old driver must be told what happened."""
    stmts = migration("V10__reassignment_and_booking_status.sql")
    joined = " ".join(stmts)
    assert "CREATE TABLE voided_ack_tokens" in joined
    assert "reason" in joined and "driver_name" in joined
    assert "ALTER TABLE cases ADD COLUMN booking_status" in joined


def test_v11_is_a_key_value_table_with_a_database_maintained_time():
    stmts = migration("V11__scheduler_state.sql")
    (stmt,) = stmts
    assert "CREATE TABLE app_state" in stmt
    assert "PRIMARY KEY (state_key)" in stmt
    assert "ON UPDATE CURRENT_TIMESTAMP" in stmt, "the row time is the database's"


@pytest.mark.parametrize("name", [
    "V5__cases.sql", "V6__booking_acknowledgements.sql", "V7__driver_phone.sql",
    "V8__case_notify.sql", "V9__ack_reminders.sql", "V10__reassignment_and_booking_status.sql",
    "V11__scheduler_state.sql",
])
def test_new_migration_has_a_human_comment(name):
    """The existing migrations explain why, not what; keep that up."""
    text = (MIGRATIONS / name).read_text(encoding="utf-8")
    comments = [line for line in text.splitlines() if line.lstrip().startswith("--")]
    assert len(comments) >= 5, f"{name} needs its rationale written down"