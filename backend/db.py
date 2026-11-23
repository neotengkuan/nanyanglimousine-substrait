"""Database access for the limousine app (OceanBase / MySQL wire protocol).

The platform provisions an OceanBase database and injects DATABASE_URL as
`mysql://user:pass@host:2881/dbname`. OceanBase speaks MySQL's wire protocol, so the
driver is asyncmy with `%s` placeholders — never asyncpg / `$1`.

All DDL lives in resources/db/migration/V*.sql (Flyway). Nothing here creates tables.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import unquote, urlparse

import asyncmy
from asyncmy.cursors import DictCursor


class DatabaseUnavailable(RuntimeError):
    """Raised when the app is configured without a database (no DATABASE_URL)."""


def is_ready() -> bool:
    """True when DATABASE_URL was configured and the pool opened."""
    return _pool is not None


_pool: asyncmy.Pool | None = None


def _dsn(url: str) -> dict[str, Any]:
    # mysql://user%40tenant:password@host:2881/dbname
    u = urlparse(url)
    return {
        "host": u.hostname or "127.0.0.1",
        "port": u.port or 3306,
        "user": unquote(u.username or ""),
        "password": unquote(u.password or ""),
        "db": (u.path or "/").lstrip("/"),
        "charset": "utf8mb4",
        "autocommit": True,
    }


async def init_pool() -> None:
    global _pool
    url = os.getenv("DATABASE_URL")
    if not url:
        return
    _pool = await asyncmy.create_pool(**_dsn(url), minsize=1, maxsize=8)


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        await _pool.wait_closed()
        _pool = None


@asynccontextmanager
async def cursor() -> AsyncIterator[DictCursor]:
    if _pool is None:
        raise DatabaseUnavailable("DATABASE_URL is not set")
    async with _pool.acquire() as conn:
        async with conn.cursor(DictCursor) as cur:
            yield cur


async def fetch_all(sql: str, args: tuple | list = ()) -> list[dict]:
    async with cursor() as cur:
        await cur.execute(sql, args)
        return list(await cur.fetchall())


async def fetch_one(sql: str, args: tuple | list = ()) -> dict | None:
    async with cursor() as cur:
        await cur.execute(sql, args)
        row = await cur.fetchone()
        return dict(row) if row else None


async def execute(sql: str, args: tuple | list = ()) -> int:
    """Run a statement and return the affected row count."""
    async with cursor() as cur:
        return await cur.execute(sql, args)