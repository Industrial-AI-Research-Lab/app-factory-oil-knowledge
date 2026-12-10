"""Evidence of a fact is a verbatim span of one indexed fragment owned by the
cited source; both the batch validator and the collection builder check it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..documents.store import open_index
from ..errors import ToolFailure
from ..fact_models import Fact

EvidenceFragments = dict[str, tuple[str, str]]


def load_evidence_fragments(path: Path, facts: list[Fact]) -> EvidenceFragments:
    """fragment_id -> (source_id, text) for every fragment the facts cite."""
    connection: sqlite3.Connection | None = None
    try:
        connection = open_index(path)
        ids = sorted({fact.evidence.fragment_id for fact in facts})
        placeholders = ",".join("?" for _ in ids)
        rows = connection.execute(
            "SELECT f.fragment_id, f.source_id, f.text "
            "FROM fragments f JOIN sources s ON s.source_id = f.source_id "
            f"WHERE f.fragment_id IN ({placeholders})",
            ids,
        ).fetchall()
        if any(
            not isinstance(row[field], str)
            for row in rows
            for field in ("fragment_id", "source_id", "text")
        ):
            raise TypeError("Evidence fragment fields must be text")
        return {row["fragment_id"]: (row["source_id"], row["text"]) for row in rows}
    except ToolFailure:
        raise
    except (sqlite3.Error, TypeError, ValueError):
        raise ToolFailure(
            "DOCUMENT_INDEX_INVALID", "Document index is invalid"
        ) from None
    finally:
        if connection is not None:
            connection.close()


def check_evidence(facts: list[Fact], fragments: EvidenceFragments) -> None:
    for fact in facts:
        fragment = fragments.get(fact.evidence.fragment_id)
        if fragment is None:
            raise ToolFailure(
                "FACT_SOURCE_INVALID",
                f"Evidence fragment of fact {fact.id!r} is not in the index: cite a "
                "fragment_id returned by search_documents or read_document_fragments",
            )
        if fragment[0] != fact.evidence.source_id:
            raise ToolFailure(
                "FACT_SOURCE_INVALID",
                f"Evidence source of fact {fact.id!r} does not own its fragment: use the "
                "source_id returned in the same row as that fragment_id",
            )
        if fact.evidence.text not in fragment[1]:
            raise ToolFailure(
                "FACT_EVIDENCE_INVALID",
                f"Evidence text of fact {fact.id!r} is not in fragment: "
                f"{fact.evidence.text[:80]!r}. Quote one contiguous span of the fragment",
            )
