"""PostgreSQL connection helpers."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from common.config import DATABASE_URL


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


def apply_schema(conn: psycopg.Connection) -> None:
    from common.config import DB_DIR

    sql = (DB_DIR / "schema.sql").read_text(encoding="utf-8")
    with conn.cursor() as cur:
        # psycopg speaks the extended protocol: send one statement at a time.
        for statement in sql.split(";"):
            statement = statement.strip()
            if statement:
                cur.execute(statement)
