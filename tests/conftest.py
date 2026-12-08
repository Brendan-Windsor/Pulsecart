"""Keep pytest from changing a database that has already been seeded.

`tests/test_schema.py` inserts fixture rows and expects each table to contain
only those rows. Truncating inside the test connection makes that true, and
the test fixture rolls the truncate back, so committed seed data stays put.
Sequence values are non-transactional, so the session restores them on the way
out.
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pulsecart:pulsecart_dev@localhost:5432/pulsecart",
)

TRUNCATE_SQL = """
TRUNCATE TABLE support_tickets, order_items, orders, subscriptions, products, customers
CASCADE
"""

_original_connect = psycopg.connect
_saved_sequences: list[tuple] | None = None


def _isolating_connect(*args, **kwargs):
    connection = _original_connect(*args, **kwargs)
    connection.execute(TRUNCATE_SQL)
    return connection


def pytest_configure(config):
    global _saved_sequences
    connection = _original_connect(DATABASE_URL)
    try:
        names = connection.execute(
            """
            SELECT sequencename
            FROM pg_sequences
            WHERE schemaname = 'public'
            ORDER BY sequencename
            """
        ).fetchall()
        _saved_sequences = []
        for (name,) in names:
            last_value, is_called = connection.execute(
                sql.SQL("SELECT last_value, is_called FROM {}").format(sql.Identifier(name))
            ).fetchone()
            _saved_sequences.append((name, last_value, is_called))
    finally:
        connection.rollback()
        connection.close()
    psycopg.connect = _isolating_connect


def pytest_unconfigure(config):
    psycopg.connect = _original_connect
    if not _saved_sequences:
        return
    connection = _original_connect(DATABASE_URL)
    try:
        for name, last_value, is_called in _saved_sequences:
            if last_value is None:
                continue
            connection.execute(
                "SELECT setval(%s::regclass, %s, %s)",
                (f"public.{name}", last_value, is_called),
            )
        connection.commit()
    finally:
        connection.close()
