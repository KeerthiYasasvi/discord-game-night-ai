from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterable, Optional

import psycopg
from psycopg.rows import dict_row

from config import get_settings, require_env


def get_conn(*, autocommit: bool = False) -> psycopg.Connection:
    settings = get_settings()
    dsn = require_env(settings.database_url, "DATABASE_URL")
    conn = psycopg.connect(dsn, row_factory=dict_row)
    conn.autocommit = autocommit
    return conn


@contextmanager
def get_cursor():
    with get_conn() as conn:
        with conn.cursor() as cur:
            yield cur


def fetch_one(query: str, params: Optional[Iterable[Any]] = None) -> Optional[dict]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            row = cur.fetchone()
            return dict(row) if row else None


def fetch_all(query: str, params: Optional[Iterable[Any]] = None) -> list[dict]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return [dict(row) for row in cur.fetchall()]


def execute(query: str, params: Optional[Iterable[Any]] = None) -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.rowcount


def fetch_value(query: str, params: Optional[Iterable[Any]] = None) -> Any:
    row = fetch_one(query, params)
    if not row:
        return None
    return next(iter(row.values()))
