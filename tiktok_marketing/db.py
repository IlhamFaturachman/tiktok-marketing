"""Database connection helpers and schema management."""

from __future__ import annotations

from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DEFAULT_DSN = "postgresql://postgres@127.0.0.1:5432/tiktok_marketing"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def get_database_url(dsn: str | None = None) -> str:
    """Resolve the DSN: explicit argument, then DATABASE_URL, then default."""
    import os

    if dsn:
        return dsn
    env = os.environ.get("DATABASE_URL")
    if env:
        return env
    return DEFAULT_DSN


def create_pool(dsn: str | None = None, **kwargs) -> ConnectionPool:
    """Open a connection pool with dict rows."""
    return ConnectionPool(
        get_database_url(dsn),
        min_size=kwargs.pop("min_size", 1),
        max_size=kwargs.pop("max_size", 10),
        kwargs={"row_factory": dict_row, **kwargs.pop("kwargs", {})},
        open=True,
    )


def apply_schema(conn: Connection) -> None:
    """Execute db/schema.sql against an open connection."""
    conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
