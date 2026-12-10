from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, ConfigDict

from .models import WebSearchResponse
from .web_discovery_request import PlannedSearch

Outcome = tuple[WebSearchResponse | None, str | None]


class QueryStats(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    rows: int
    new_rows: int
    failed: str | None
    slices: int
    slice_failures: dict[str, int]


class DiscoveryStats(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_rows: int
    unique_rows: int
    dropped_out_of_window: int
    dropped_conflict: int
    dropped_excluded: int
    dedupe_merged: int
    returned: int
    seed_terms: list[str]
    queries: list[QueryStats]


def query_stats(
    searches: list[PlannedSearch],
    outcomes: list[Outcome],
    new_rows: dict[str, int],
) -> list[QueryStats]:
    by_query: dict[str, list[Outcome]] = {}
    for search, outcome in zip(searches, outcomes):
        by_query.setdefault(search.query_id, []).append(outcome)
    stats = []
    for query_id, slices in by_query.items():
        codes = [code for result, code in slices if result is None]
        stats.append(
            QueryStats(
                id=query_id,
                rows=sum(
                    len(result.results) for result, _ in slices if result is not None
                ),
                new_rows=new_rows.get(query_id, 0),
                failed=codes[0] if len(codes) == len(slices) else None,
                slices=len(slices),
                slice_failures=dict(Counter(codes)),
            )
        )
    return stats
