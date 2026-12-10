from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import date
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict

from .config import Settings
from .discovery_receipts import issue_discovery_receipt, issue_stats_receipt
from .errors import ToolFailure
from .query_plan import query_plan_sha256, seed_queries
from .search_evidence import issue_search_receipt
from .tavily import TavilyClient
from .web_discovery_merge import MergedCandidate, merge_rows
from .web_discovery_request import (
    MAX_DISCOVERY_CANDIDATES,
    DiscoveryRequest,
    PlannedSearch,
    discovery_request,
    planned_searches,
)
from .web_discovery_stats import DiscoveryStats, Outcome, query_stats

__all__ = [
    "MAX_DISCOVERY_CANDIDATES",
    "DiscoveryRequest",
    "DiscoveryResponse",
    "discover_web_sources_impl",
    "discovery_request",
]

logger = logging.getLogger(__name__)
DISCOVERY_CONCURRENCY = 4
SNIPPET_CHARS = 600
# Retrying these on another query repeats the same refusal, so when they sink
# every query they are the answer, not a detail of a generic failure.
_ACCOUNT_FAILURES = frozenset({"PROVIDER_AUTH", "PROVIDER_RATE_LIMIT"})


class DiscoveryCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    url: str
    title: str
    snippet: str
    published_date: date | None
    date_status: Literal["in_window", "unknown"]
    best_score: float
    matched_query_ids: list[str]
    search_receipt: str
    discovery_receipt: str


class DiscoveryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    request_id: str
    round: int
    requested_at: str | None
    plan_sha256: str
    candidates: list[DiscoveryCandidate]
    stats: DiscoveryStats
    stats_receipt: str


def _within_window(published: date | None, request: DiscoveryRequest) -> bool:
    if published is None:
        return True
    if request.start_date is not None and published < request.start_date:
        return False
    return request.end_date is None or published <= request.end_date


def _candidate(
    merged: MergedCandidate, request_id: str, signing_key: str | bytes
) -> DiscoveryCandidate:
    row = merged.row
    published = row.published_date.isoformat() if row.published_date else None
    evidence = {
        "request_id": request_id,
        "source_id": row.source_id,
        "url": row.url,
        "published_date": published,
    }
    return DiscoveryCandidate(
        source_id=row.source_id,
        url=row.url,
        title=row.title,
        snippet=row.snippet[:SNIPPET_CHARS],
        published_date=row.published_date,
        date_status="unknown" if published is None else "in_window",
        best_score=merged.best_score,
        matched_query_ids=merged.matched_query_ids,
        search_receipt=issue_search_receipt(evidence, signing_key),
        discovery_receipt=issue_discovery_receipt(
            request_id, row.source_id, merged.matched_query_ids, signing_key
        ),
    )


async def _search_all(
    searches: list[PlannedSearch],
    tavily: TavilyClient,
    settings: Settings,
    identifier: str,
) -> list[Outcome]:
    semaphore = asyncio.Semaphore(DISCOVERY_CONCURRENCY)

    async def run(search: PlannedSearch) -> Outcome:
        request_id = search.request_id(identifier)
        async with semaphore:
            try:
                async with asyncio.timeout(settings.query_timeout_seconds):
                    result = await tavily.search(search.request, request_id=request_id)
            except TimeoutError:
                logger.warning(
                    "[WEB_DISCOVERY] request_id=%s timeout_seconds=%s "
                    "code=PROVIDER_TIMEOUT — query exceeded its own time limit",
                    request_id,
                    settings.query_timeout_seconds,
                )
                return None, "PROVIDER_TIMEOUT"
            except ToolFailure as failure:
                return None, failure.code
        return result, None

    tasks = [asyncio.create_task(run(search)) for search in searches]
    try:
        done, pending = await asyncio.wait(
            tasks, timeout=settings.discovery_budget_seconds
        )
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if pending:
        logger.warning(
            "[WEB_DISCOVERY] request_id=%s unfinished=%d budget_seconds=%s "
            "code=BUDGET_EXCEEDED — discovery budget ran out, returning what finished",
            identifier,
            len(pending),
            settings.discovery_budget_seconds,
        )
    return [
        task.result() if task in done else (None, "BUDGET_EXCEEDED") for task in tasks
    ]


def _all_failed(codes: Counter[str], identifier: str, searches: int) -> ToolFailure:
    code = codes.most_common(1)[0][0]
    logger.warning(
        "[WEB_DISCOVERY] request_id=%s searches=%d code=%s — every planned search failed",
        identifier,
        searches,
        code,
    )
    message = f"Search provider failed for all {searches} planned searches"
    if code in _ACCOUNT_FAILURES:
        return ToolFailure(code, message)
    return ToolFailure("PROVIDER_FAILED", message, detail=code)


async def discover_web_sources_impl(
    request: DiscoveryRequest,
    client: httpx.AsyncClient,
    *,
    settings: Settings,
    request_id: str | None = None,
) -> DiscoveryResponse:
    identifier = request_id or uuid4().hex
    seeds = seed_queries(request.plan, request.seed_terms)
    plan_sha256 = query_plan_sha256(request.plan, seeds)
    searches = planned_searches(request)
    outcomes = await _search_all(
        searches, TavilyClient(settings, client), settings, identifier
    )
    failures = Counter(code for result, code in outcomes if result is None)
    if sum(failures.values()) == len(outcomes):
        raise _all_failed(failures, identifier, len(searches))
    answers = [
        (search.query_id, result.results)
        for search, (result, _) in zip(searches, outcomes)
        if result is not None
    ]
    merged = merge_rows(
        answers,
        in_window=lambda published: _within_window(published, request),
        excluded_source_ids=frozenset(request.exclude_source_ids),
    )
    candidates = [
        _candidate(item, identifier, settings.bundle_receipt_key)
        for item in merged.candidates[: request.max_candidates]
    ]
    stats = DiscoveryStats(
        raw_rows=merged.raw_rows,
        unique_rows=len(merged.candidates),
        dropped_out_of_window=merged.dropped_out_of_window,
        dropped_conflict=merged.dropped_conflict,
        dropped_excluded=merged.dropped_excluded,
        dedupe_merged=merged.dedupe_merged,
        returned=len(candidates),
        seed_terms=list(request.seed_terms),
        queries=query_stats(searches, outcomes, merged.new_rows),
    )
    logger.info(
        "[WEB_DISCOVERY] request_id=%s round=%d queries=%d searches=%d failed=%d "
        "raw_rows=%d unique=%d out_of_window=%d conflict=%d excluded=%d "
        "dedupe_merged=%d returned=%d — completed",
        identifier,
        request.round,
        len(stats.queries),
        len(searches),
        sum(failures.values()),
        stats.raw_rows,
        stats.unique_rows,
        stats.dropped_out_of_window,
        stats.dropped_conflict,
        stats.dropped_excluded,
        stats.dedupe_merged,
        stats.returned,
    )
    return DiscoveryResponse(
        request_id=identifier,
        round=request.round,
        requested_at=request.requested_at,
        plan_sha256=plan_sha256,
        candidates=candidates,
        stats=stats,
        stats_receipt=issue_stats_receipt(
            identifier,
            plan_sha256,
            stats.model_dump(mode="json"),
            settings.bundle_receipt_key,
        ),
    )
