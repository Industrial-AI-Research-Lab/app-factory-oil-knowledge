from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ..documents.store import open_index
from ..errors import ToolFailure
from ..fact_models import EntityFact, Fact, ObservationFact, RelationFact
from ..facts.evidence import check_evidence
from ..json_codec import canonical_json
from . import SCHEMA_VERSION
from .schema import create_statements


def build_database(
    index_path: Path,
    collection_path: Path,
    facts: list[Fact],
    metadata: dict[str, Any],
) -> dict[str, int]:
    sources, fragments = _source_data(index_path)
    check_evidence(facts, {fid: (row[1], row[3]) for fid, row in fragments.items()})
    connection = sqlite3.connect(collection_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        _create_schema(connection)
        connection.executemany(
            "INSERT INTO metadata(key, value_json) VALUES (?, ?)",
            [(key, canonical_json(value)) for key, value in metadata.items()],
        )
        connection.executemany(
            "INSERT INTO source_status(source_id, filename, content_type, status) "
            "VALUES (?, ?, ?, 'indexed')",
            sources,
        )
        connection.executemany(
            "INSERT INTO fragments(fragment_id, source_id, locator, text) "
            "VALUES (?, ?, ?, ?)",
            fragments.values(),
        )
        _insert_facts(connection, facts)
        if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ToolFailure("COLLECTION_INVALID", "Collection integrity check failed")
        connection.commit()
    except ToolFailure:
        connection.rollback()
        raise
    except (sqlite3.Error, TypeError, ValueError) as exc:
        connection.rollback()
        raise ToolFailure(
            "COLLECTION_INVALID", "Collection could not be built"
        ) from exc
    finally:
        connection.close()
    return {
        "nodes": sum(isinstance(fact, EntityFact) for fact in facts),
        "relations": sum(isinstance(fact, RelationFact) for fact in facts),
        "observations": sum(isinstance(fact, ObservationFact) for fact in facts),
        "fragments": len(fragments),
        "source_status": len(sources),
    }


def _source_data(
    index_path: Path,
) -> tuple[list[tuple[str, str, str]], dict[str, tuple[str, str, str, str]]]:
    connection: sqlite3.Connection | None = None
    try:
        connection = open_index(index_path)
        sources = [
            tuple(row)
            for row in connection.execute(
                "SELECT source_id, filename, content_type FROM sources ORDER BY source_id"
            )
        ]
        fragments = {
            row[0]: tuple(row)
            for row in connection.execute(
                "SELECT fragment_id, source_id, locator, text FROM fragments "
                "ORDER BY fragment_id"
            )
        }
        return sources, fragments
    except (sqlite3.Error, TypeError, ValueError):
        raise ToolFailure(
            "DOCUMENT_INDEX_INVALID", "Document index is invalid"
        ) from None
    finally:
        if connection is not None:
            connection.close()


def _create_schema(connection: sqlite3.Connection) -> None:
    for statement in create_statements():
        connection.execute(statement)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _insert_facts(connection: sqlite3.Connection, facts: list[Fact]) -> None:
    for fact in sorted(facts, key=lambda item: (item.kind, item.id)):
        evidence = fact.evidence
        if isinstance(fact, EntityFact):
            connection.execute(
                "INSERT INTO nodes VALUES (?, ?, ?, ?, ?)",
                (
                    fact.id,
                    fact.type_id,
                    canonical_json(fact.properties),
                    evidence.source_id,
                    evidence.fragment_id,
                ),
            )
        elif isinstance(fact, RelationFact):
            connection.execute(
                "INSERT INTO relations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fact.id,
                    fact.type_id,
                    fact.source_entity_id,
                    fact.source_type_id,
                    fact.target_entity_id,
                    fact.target_type_id,
                    evidence.source_id,
                    evidence.fragment_id,
                ),
            )
        else:
            connection.execute(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fact.id,
                    fact.type_id,
                    fact.subject_entity_id,
                    fact.subject_type_id,
                    canonical_json(fact.value),
                    fact.unit,
                    canonical_json(fact.conditions),
                    evidence.source_id,
                    evidence.fragment_id,
                ),
            )
