"""Read-only access to a collection file under the query guard, with every
SQLite and shape error translated once, at the boundary."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..errors import ToolFailure
from . import SCHEMA_VERSION
from .security import QueryGuard, install_query_guard, query_failure

INVALID_COLLECTION = ("COLLECTION_INVALID", "Collection is invalid or unsupported")
QUERY_NOT_EXECUTED = ("SQLITE_QUERY_INVALID", "SQLite query could not be executed")


@contextmanager
def opened_collection(
    path: Path,
    operation_budget: int,
    max_value_bytes: int,
    *,
    failure: tuple[str, str] = INVALID_COLLECTION,
) -> Iterator[tuple[sqlite3.Connection, QueryGuard]]:
    """Yields (connection, guard). Opening a file that is not a collection
    fails as COLLECTION_INVALID; an error raised while the block runs fails
    as ``failure`` unless the guard explains it (denied, budget, value size)."""
    connection = sqlite3.connect(
        f"file:{path.as_posix()}?mode=ro&immutable=1", uri=True
    )
    guard: QueryGuard | None = None
    try:
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            guard = install_query_guard(connection, operation_budget, max_value_bytes)
            metadata = dict(connection.execute("SELECT key, value_json FROM metadata"))
            if (
                version != SCHEMA_VERSION
                or json.loads(metadata.get("schema_version", "null")) != SCHEMA_VERSION
            ):
                raise ValueError("unsupported collection schema")
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise _translated(guard, exc, INVALID_COLLECTION) from None
        try:
            yield connection, guard
        except ToolFailure:
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise _translated(guard, exc, failure) from None
    finally:
        connection.close()


def _translated(
    guard: QueryGuard | None, error: Exception, default: tuple[str, str]
) -> ToolFailure:
    if guard is not None:
        explained = (
            query_failure(guard, error)
            if isinstance(error, sqlite3.Error)
            else guard.failure()
        )
        if explained is not None:
            return explained
    return ToolFailure(*default)
