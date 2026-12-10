"""Argument checks of the document read tools, before any download happens."""

from __future__ import annotations

import re

from ..errors import ToolFailure

MAX_QUERY_CHARS = 2_000
MAX_RESULT_LIMIT = 20
MAX_ID_LIST = 100
MAX_FRAGMENT_CHARS = 8_000
_FRAGMENT_ID = re.compile(r"[0-9a-f]{64}")


def search_query(query: object) -> tuple[str, list[str]]:
    """(FTS5 match expression, query tokens)."""
    if (
        not isinstance(query, str)
        or not query.strip()
        or "\x00" in query
        or len(query) > MAX_QUERY_CHARS
    ):
        raise ToolFailure("INPUT_INVALID", "query must contain searchable text")
    tokens = re.findall(r"[^\W_]+", query, re.UNICODE)
    if not tokens:
        raise ToolFailure("INPUT_INVALID", "query must contain searchable text")
    # Agents describe what they look for in many words; requiring every word
    # returns nothing, so any word matches and bm25 ranks fuller matches first.
    return " OR ".join(f'"{token}"' for token in tokens), tokens


def source_ids(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ToolFailure("INPUT_INVALID", "source_ids must be a list or null")
    if len(value) > MAX_ID_LIST:
        raise ToolFailure(
            "INPUT_INVALID", f"source_ids must contain at most {MAX_ID_LIST} entries"
        )
    if any(
        not isinstance(item, str)
        or not item.strip()
        or item != item.strip()
        or "\x00" in item
        for item in value
    ):
        raise ToolFailure("INPUT_INVALID", "source_ids must contain non-empty strings")
    return list(dict.fromkeys(value))


def fragment_ids(value: object) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ToolFailure("INPUT_INVALID", "fragment_ids must be a non-empty list")
    if len(value) > MAX_ID_LIST:
        raise ToolFailure(
            "INPUT_INVALID", f"fragment_ids must contain at most {MAX_ID_LIST} entries"
        )
    if any(
        not isinstance(item, str) or _FRAGMENT_ID.fullmatch(item) is None
        for item in value
    ):
        raise ToolFailure(
            "INPUT_INVALID", "fragment_ids must contain non-empty strings"
        )
    return value


def result_limit(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_RESULT_LIMIT
    ):
        raise ToolFailure(
            "INPUT_INVALID", f"limit must be between 1 and {MAX_RESULT_LIMIT}"
        )
    return value


def fragment_chars(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_FRAGMENT_CHARS
    ):
        raise ToolFailure(
            "INPUT_INVALID",
            f"max_chars_per_fragment must be between 1 and {MAX_FRAGMENT_CHARS}",
        )
    return value
