from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path
from typing import Any

from ..artifact_cache import local_artifact
from ..config import Settings
from ..errors import ToolFailure
from . import (
    DocumentFragment,
    ReadDocumentFragmentsResult,
    SearchDocumentsResult,
    SearchHit,
)
from .excerpts import document_excerpt
from . import inputs
from .formats import parse_json_object
from .inputs import MAX_FRAGMENT_CHARS
from .store import open_index

logger = logging.getLogger(__name__)


async def search_documents_impl(
    index_url: str,
    query: str,
    source_ids: list[str] | None = None,
    limit: int = 20,
    expected_index_sha256: str | None = None,
) -> SearchDocumentsResult:
    fts_query, tokens = inputs.search_query(query)
    selected_sources = inputs.source_ids(source_ids)
    limit = inputs.result_limit(limit)
    async with local_artifact(
        index_url,
        max_bytes=Settings.from_env().max_download_bytes,
        expected_sha256=expected_index_sha256,
    ) as index:
        results = await asyncio.to_thread(
            _search_index,
            index.path,
            fts_query,
            tokens,
            selected_sources,
            limit,
        )
    logger.info(
        "[DOCUMENT_SEARCH] source_filter_count=%s limit=%d result_count=%d — completed",
        "all" if selected_sources is None else len(selected_sources),
        limit,
        len(results),
    )
    return SearchDocumentsResult(results=results)


async def read_document_fragments_impl(
    index_url: str,
    fragment_ids: list[str],
    max_chars_per_fragment: int = MAX_FRAGMENT_CHARS,
    expected_index_sha256: str | None = None,
) -> ReadDocumentFragmentsResult:
    requested_ids = inputs.fragment_ids(fragment_ids)
    max_chars_per_fragment = inputs.fragment_chars(max_chars_per_fragment)
    async with local_artifact(
        index_url,
        max_bytes=Settings.from_env().max_download_bytes,
        expected_sha256=expected_index_sha256,
    ) as index:
        fragments = await asyncio.to_thread(
            _read_fragments,
            index.path,
            requested_ids,
            max_chars_per_fragment,
        )
    logger.info(
        "[DOCUMENT_SEARCH] operation=read requested=%d returned=%d — completed",
        len(requested_ids),
        len(fragments),
    )
    return ReadDocumentFragmentsResult(fragments=fragments)


def _search_index(
    path: Path,
    fts_query: str,
    query_tokens: list[str],
    source_ids: list[str] | None,
    limit: int,
) -> list[SearchHit]:
    connection: sqlite3.Connection | None = None
    try:
        connection = open_index(path)
        filters = ""
        parameters: list[Any] = [fts_query]
        if source_ids is not None:
            if not source_ids:
                return []
            placeholders = ", ".join("?" for _ in source_ids)
            filters = f" AND f.source_id IN ({placeholders})"
            parameters.extend(source_ids)
        parameters.append(limit)
        rows = connection.execute(
            "SELECT f.fragment_id, f.source_id, s.filename, s.content_type, "
            "f.locator, f.text, f.metadata_json, s.metadata_json AS source_metadata_json, "
            "bm25(fragment_search) AS score "
            "FROM fragment_search "
            "JOIN fragments f ON f.fragment_id = fragment_search.fragment_id "
            "JOIN sources s ON s.source_id = f.source_id "
            "WHERE fragment_search MATCH ?"
            f"{filters} ORDER BY score, f.fragment_id LIMIT ?",
            parameters,
        ).fetchall()
        return [
            SearchHit(
                fragment_id=row["fragment_id"],
                source_id=row["source_id"],
                filename=row["filename"],
                content_type=row["content_type"],
                locator=row["locator"],
                excerpt=document_excerpt(row["text"], query_tokens),
                score=float(row["score"]),
                metadata=parse_json_object(row["metadata_json"]),
                source_metadata=parse_json_object(row["source_metadata_json"]),
            )
            for row in rows
        ]
    except ToolFailure:
        raise
    except (sqlite3.Error, TypeError, ValueError, AttributeError):
        raise ToolFailure(
            "DOCUMENT_INDEX_INVALID",
            "Document index is invalid or truncated",
        ) from None
    finally:
        if connection is not None:
            connection.close()


def _read_fragments(
    path: Path,
    fragment_ids: list[str],
    max_chars: int,
) -> list[DocumentFragment]:
    connection: sqlite3.Connection | None = None
    try:
        connection = open_index(path)
        unique_ids = list(dict.fromkeys(fragment_ids))
        placeholders = ", ".join("?" for _ in unique_ids)
        rows = connection.execute(
            "SELECT f.fragment_id, f.source_id, s.filename, s.content_type, "
            "f.locator, f.text, f.text_sha256, f.metadata_json, "
            "s.metadata_json AS source_metadata_json "
            "FROM fragments f JOIN sources s ON s.source_id = f.source_id "
            f"WHERE f.fragment_id IN ({placeholders})",
            unique_ids,
        ).fetchall()
        by_id = {row["fragment_id"]: row for row in rows}
        if any(fragment_id not in by_id for fragment_id in unique_ids):
            raise ToolFailure(
                "DOCUMENT_FRAGMENT_NOT_FOUND",
                "One or more document fragments were not found",
            )
        return [
            _document_fragment(by_id[fragment_id], max_chars)
            for fragment_id in fragment_ids
        ]
    except ToolFailure:
        raise
    except (sqlite3.Error, TypeError, ValueError, AttributeError):
        raise ToolFailure(
            "DOCUMENT_INDEX_INVALID",
            "Document index is invalid or truncated",
        ) from None
    finally:
        if connection is not None:
            connection.close()


def _document_fragment(row: sqlite3.Row, max_chars: int) -> DocumentFragment:
    text = row["text"]
    return DocumentFragment(
        fragment_id=row["fragment_id"],
        source_id=row["source_id"],
        filename=row["filename"],
        content_type=row["content_type"],
        locator=row["locator"],
        text=text[:max_chars],
        text_sha256=row["text_sha256"],
        truncated=len(text) > max_chars,
        metadata=parse_json_object(row["metadata_json"]),
        source_metadata=parse_json_object(row["source_metadata_json"]),
    )
