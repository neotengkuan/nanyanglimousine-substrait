"""A little durable key/value state, for facts that must outlive the container.

Only operational state belongs here — the last scheduler run, that sort of thing — not
business data, which has tables of its own with the columns it needs.

Each value is a short string. Times are stored as the same naive wall-clock ISO string the
rest of the app uses (`chat.service_now()`), so a value read back here means the same hour
as a `created_at` from any other table.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import chat
import db

log = logging.getLogger(__name__)

LAST_SCHEDULER_RUN = "ack_check.last_scheduler_run"


async def set_value(key: str, value: str) -> None:
    await db.execute(
        """
        INSERT INTO app_state (state_key, value) VALUES (%s, %s)
        ON DUPLICATE KEY UPDATE value = VALUES(value)
        """,
        (key, value),
    )


async def get_value(key: str) -> str | None:
    row = await db.fetch_one(
        "SELECT value FROM app_state WHERE state_key = %s", (key,)
    )
    return str(row["value"]) if row else None


async def stamp_now(key: str, at: datetime | None = None) -> str:
    """Write the current service time under `key` and return it as an ISO string."""
    moment = at or chat.service_now()
    value = moment.strftime("%Y-%m-%dT%H:%M:%S")
    await set_value(key, value)
    return value


async def get_time(key: str) -> str | None:
    """The stored ISO time for `key`, or None if it has never been written."""
    try:
        return await get_value(key)
    except Exception:          # noqa: BLE001 — a missing stamp must not break a page
        log.warning("could not read %s from app_state", key, exc_info=True)
        return None