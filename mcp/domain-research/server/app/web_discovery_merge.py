from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit, urlunsplit

from .models import WebSearchResult

_TRACKING_PARAMETERS = frozenset({"fbclid", "yclid", "gclid", "_ga"})


def _is_tracking(parameter: str) -> bool:
    name = parameter.split("=", 1)[0].casefold()
    return name.startswith("utm_") or name in _TRACKING_PARAMETERS


def dedupe_key(url: str) -> str:
    parts = urlsplit(url)
    kept = [item for item in parts.query.split("&") if item and not _is_tracking(item)]
    return urlunsplit(parts._replace(query="&".join(kept), fragment=""))


@dataclass
class _Group:
    rows: list[tuple[str, WebSearchResult]] = field(default_factory=list)
    out_of_window: int = 0
    excluded: bool = False


@dataclass(frozen=True)
class MergedCandidate:
    row: WebSearchResult
    matched_query_ids: list[str]
    best_score: float


@dataclass
class MergeResult:
    candidates: list[MergedCandidate] = field(default_factory=list)
    new_rows: dict[str, int] = field(default_factory=dict)
    raw_rows: int = 0
    dropped_out_of_window: int = 0
    dropped_conflict: int = 0
    dropped_excluded: int = 0
    dedupe_merged: int = 0


def _representative(rows: list[tuple[str, WebSearchResult]]) -> WebSearchResult:
    return min(
        (row for _, row in rows),
        key=lambda row: (row.published_date is None, -row.score, row.url),
    )


def merge_rows(
    answers: list[tuple[str, list[WebSearchResult]]],
    *,
    in_window: Callable[[date | None], bool],
    excluded_source_ids: Collection[str],
) -> MergeResult:
    """A URL that any query dated outside the window is dropped as a conflict,
    even when other queries saw it undated or inside the window. An excluded
    source_id drops every tracking variant that shares its dedupe key."""
    result = MergeResult()
    groups: dict[str, _Group] = {}
    for query_id, rows in answers:
        for row in rows:
            result.raw_rows += 1
            group = groups.setdefault(dedupe_key(row.url), _Group())
            group.excluded = group.excluded or row.source_id in excluded_source_ids
            if in_window(row.published_date):
                group.rows.append((query_id, row))
            else:
                group.out_of_window += 1
    merged = []
    for group in groups.values():
        if group.excluded:
            result.dropped_excluded += len(group.rows) + group.out_of_window
            continue
        result.dropped_out_of_window += group.out_of_window
        if not group.rows:
            continue
        if group.out_of_window:
            result.dropped_conflict += 1
            continue
        first_query = group.rows[0][0]
        result.new_rows[first_query] = result.new_rows.get(first_query, 0) + 1
        result.dedupe_merged += len({row.source_id for _, row in group.rows}) - 1
        merged.append(
            MergedCandidate(
                row=_representative(group.rows),
                matched_query_ids=sorted({query_id for query_id, _ in group.rows}),
                best_score=max(row.score for _, row in group.rows),
            )
        )
    result.candidates = sorted(
        merged,
        key=lambda item: (-len(item.matched_query_ids), -item.best_score, item.row.url),
    )
    return result
