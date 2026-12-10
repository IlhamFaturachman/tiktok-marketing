"""Database connection helpers and schema management."""

from __future__ import annotations

import os
from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DEFAULT_DSN = "postgresql://postgres@127.0.0.1:5432/tiktok_marketing"


def schema_path() -> Path:
    """Locate schema.sql: env override, packaged copy, then the repo db/ dir.

    A wheel install ships no db/ directory, so the repo-relative path alone
    breaks once the package is installed outside a checkout.
    """
    package_dir = Path(__file__).resolve().parent
    candidates = []
    override = os.environ.get("TIKTOK_SCHEMA_PATH")
    if override:
        candidates.append(Path(override))
    candidates.append(package_dir / "schema.sql")
    candidates.append(package_dir.parent / "db" / "schema.sql")
    # Installed from a wheel, __file__ lives in site-packages where no db/ dir
    # exists. The Docker image and a repo checkout both keep db/schema.sql
    # under the working directory, so try that too.
    candidates.append(Path.cwd() / "db" / "schema.sql")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "schema.sql not found; set TIKTOK_SCHEMA_PATH or run from the repo checkout"
    )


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
    """Open a connection pool with dict rows.

    Every keyword argument is forwarded to ``ConnectionPool`` (min_size,
    max_size, timeout, open, ...); ``kwargs`` carries per-connection options
    and is merged with ``row_factory`` instead of replacing it.
    """
    connection_kwargs = {"row_factory": dict_row, **kwargs.pop("kwargs", {})}
    kwargs.setdefault("min_size", 1)
    kwargs.setdefault("max_size", 10)
    kwargs.setdefault("open", True)
    return ConnectionPool(
        get_database_url(dsn),
        kwargs=connection_kwargs,
        **kwargs,
    )


def apply_schema(conn: Connection) -> None:
    """Execute schema.sql against an open connection."""
    conn.execute(schema_path().read_text(encoding="utf-8"))
