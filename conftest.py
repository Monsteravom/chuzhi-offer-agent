"""Shared fixtures: an isolated lab_test database seeded from the real files."""

from __future__ import annotations

import os

# Must be set before common.config is imported anywhere in the test process.
# 127.0.0.1, not localhost: localhost resolution stalls ~21s per connection here.
os.environ["DATABASE_URL"] = "postgresql://lab:lab@127.0.0.1:5432/lab_test"
# Tests must be deterministic and offline: never call a real model just because
# the developer's .env has a key. LLM-path tests pass mode="llm" explicitly or
# monkeypatch config.
os.environ["AGENT_MODE"] = "fallback"

import psycopg
import pytest
from psycopg.rows import dict_row

import db.seed as seed_mod
from data_backend.matching.resolver import load_resolver

ADMIN_URL = "postgresql://lab:lab@127.0.0.1:5432/postgres"


@pytest.fixture(scope="session")
def db():
    try:
        admin = psycopg.connect(ADMIN_URL, autocommit=True)
    except psycopg.OperationalError as error:
        pytest.skip(f"PostgreSQL not available: {error}")
    try:
        admin.execute("DROP DATABASE IF EXISTS lab_test")
        admin.execute("CREATE DATABASE lab_test")
        admin.close()

        seed_mod.seed()

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        yield conn
        conn.close()

        admin = psycopg.connect(ADMIN_URL, autocommit=True)
        admin.execute("DROP DATABASE IF EXISTS lab_test")
        admin.close()
    finally:
        try:
            admin.close()
        except Exception:
            pass


@pytest.fixture(scope="session")
def resolver(db):
    return load_resolver(db)
