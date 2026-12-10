from __future__ import annotations

import logging
import sqlite3

from .collection.security import install_query_guard
from .config import Settings

logger = logging.getLogger(__name__)


def json_each_runs_under_query_guard() -> bool:
    # SQLite before 3.45 declares the json_each virtual table through an authorizer action the
    # read-only guard denies; the analyst label subqueries and the calculator SQL all rely on it.
    connection = sqlite3.connect(":memory:")
    try:
        guard = install_query_guard(connection, 1000, 1000)
        connection.execute("SELECT value FROM json_each('[1]')").fetchall()
        return not guard.denied
    except sqlite3.Error:
        return False
    finally:
        connection.close()


def run(mcp) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    if not json_each_runs_under_query_guard():
        logger.error(
            "[SERVICE] sqlite=%s — refusing to start: json_each is denied by the query guard",
            sqlite3.sqlite_version,
        )
        raise SystemExit(1)
    logger.info(
        "[SERVICE] sqlite=%s — json_each runs under the query guard",
        sqlite3.sqlite_version,
    )
    settings = Settings.from_env()
    logger.info(
        "[SERVICE] name=domain-research-mcp host=%s port=%d — starting",
        settings.host,
        settings.port,
    )
    mcp.run(
        transport="http",
        host=settings.host,
        port=settings.port,
    )
