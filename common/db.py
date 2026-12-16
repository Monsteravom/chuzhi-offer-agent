"""PostgreSQL connection helpers."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from common.config import DB_DIR, DATABASE_URL
from common.sql import split_statements


def connect() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def run_script(conn: psycopg.Connection, sql: str) -> None:
    """Execute every statement in a SQL script against one connection."""
    with conn.cursor() as cur:
        for statement in split_statements(sql):
            cur.execute(statement)


def apply_schema(conn: psycopg.Connection) -> None:
    run_script(conn, (DB_DIR / "schema.sql").read_text(encoding="utf-8"))
