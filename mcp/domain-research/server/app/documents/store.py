"""Layout of the document index artifact: the one place that knows its
tables, its schema version and how to open a copy read-only."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..errors import ToolFailure

SCHEMA_VERSION = 1
SCHEMA_STATEMENTS = (
    "CREATE TABLE index_metadata (schema_version INTEGER NOT NULL)",
    (
        "CREATE TABLE sources (source_id TEXT PRIMARY KEY, filename TEXT NOT NULL, "
        "content_type TEXT NOT NULL, metadata_json TEXT NOT NULL)"
    ),
    (
        "CREATE TABLE fragments (fragment_id TEXT PRIMARY KEY, "
        "source_id TEXT NOT NULL REFERENCES sources(source_id), "
        "locator TEXT NOT NULL, text TEXT NOT NULL, text_sha256 TEXT NOT NULL, "
        "metadata_json TEXT NOT NULL, UNIQUE(source_id, locator))"
    ),
    (
        "CREATE VIRTUAL TABLE fragment_search USING fts5("
        "fragment_id UNINDEXED, text, tokenize='unicode61')"
    ),
)


def open_index(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"file:{path.as_posix()}?mode=ro&immutable=1",
        uri=True,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        metadata = connection.execute(
            "SELECT schema_version FROM index_metadata"
        ).fetchone()
        if version == SCHEMA_VERSION and metadata and metadata[0] == SCHEMA_VERSION:
            return connection
    except (sqlite3.Error, TypeError):
        connection.close()
        raise
    connection.close()
    raise ToolFailure(
        "DOCUMENT_INDEX_VERSION_UNSUPPORTED",
        "Document index schema version is not supported",
    )
