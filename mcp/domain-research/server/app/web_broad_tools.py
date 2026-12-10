from __future__ import annotations

from typing import Annotated, Literal
from uuid import uuid4

from fastmcp import FastMCP
from pydantic import Field

from .config import Settings
from .http_io import http_client
from .models import DomainFilters, SearchDate
from .news.research_models import (
    NewsResearchBrief,
    NewsResearchCritique,
    NewsResearchDecisions,
    ScreeningCounts,
)
from .news.research_result import finalize_news_research_impl
from .query_plan import QueryPlan
from .snapshot_quotes import (
    MAX_QUOTE_SPANS,
    SIGN_QUOTES_DESCRIPTION,
    QuoteSpan,
    SignQuotesRequest,
    VerbatimQuote,
    sign_snapshot_quotes_impl,
)
from .tool_result import log_outcome, tool_result
from .web_discovery import (
    MAX_DISCOVERY_CANDIDATES,
    discover_web_sources_impl,
    discovery_request,
)
from .web_discovery_request import (
    CandidateCount,
    ExcludedSourceIds,
    RequestedAt,
    RoundNumber,
    SeedTerms,
)
from .web_input_validation import InputValidationMiddleware
from .web_snapshot import SnapshotRequest, snapshot_web_sources_impl
from .web_snapshot_base import BASE_BUNDLE_DESCRIPTION
from .web_snapshot_request import BaseBundle, DiscoveryRound
from .web_sources import ReadWebFragmentsRequest, read_web_fragments_impl


async def discover_web_sources(
    query_plan: QueryPlan,
    start_date: SearchDate | None = None,
    end_date: SearchDate | None = None,
    include_domains: DomainFilters | None = None,
    exclude_domains: DomainFilters | None = None,
    max_candidates: CandidateCount = MAX_DISCOVERY_CANDIDATES,
    exclude_source_ids: ExcludedSourceIds | None = None,
    seed_terms: SeedTerms | None = None,
    requested_at: RequestedAt | None = None,
    round: RoundNumber = 1,
) -> dict:
    request_id = uuid4().hex

    async def run():
        request = discovery_request(
            {
                "round": round,
                "query_plan": query_plan,
                "start_date": start_date,
                "end_date": end_date,
                "include_domains": include_domains,
                "exclude_domains": exclude_domains,
                "max_candidates": max_candidates,
                "exclude_source_ids": exclude_source_ids,
                "seed_terms": seed_terms,
                "requested_at": requested_at,
            }
        )
        settings = Settings.from_env()
        async with http_client(settings) as client:
            return await discover_web_sources_impl(
                request, client, settings=settings, request_id=request_id
            )

    return await tool_result(run(), request_id=request_id)


async def snapshot_web_sources(
    search_evidence: list[dict],
    upload_url: str,
    query: str,
    query_plan_sha256: str,
    extract_depth: Literal["basic", "advanced"] = "advanced",
    discovery_rounds: list[DiscoveryRound] | None = None,
    requested_at: Annotated[
        RequestedAt | None,
        Field(
            description="ISO 8601 UTC time of the request, set by the caller; "
            "required with discovery_rounds. It dates the bundle, so the same "
            "request saves the same bytes; without it the server clock is used."
        ),
    ] = None,
    base_bundle: Annotated[
        BaseBundle | None, Field(description=BASE_BUNDLE_DESCRIPTION)
    ] = None,
) -> dict:
    request_id = uuid4().hex

    async def run():
        request = SnapshotRequest(
            search_evidence=search_evidence,
            upload_url=upload_url,
            query=query,
            query_plan_sha256=query_plan_sha256,
            extract_depth=extract_depth,
            discovery_rounds=discovery_rounds,
            requested_at=requested_at,
            base_bundle=base_bundle,
        )
        settings = Settings.from_env()
        async with (
            http_client(settings) as tavily_client,
            http_client(settings) as object_client,
        ):
            return await snapshot_web_sources_impl(
                request,
                tavily_client,
                object_client,
                api_key=settings.tavily_api_key,
                bundle_receipt_key=settings.bundle_receipt_key,
                base_url=settings.tavily_base_url,
                request_id=request_id,
                timeout_seconds=settings.request_timeout_seconds,
                budget_seconds=settings.snapshot_budget_seconds,
            )

    return await tool_result(run(), request_id=request_id)


async def read_web_snapshot(
    bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    source_ids: list[str],
    start: int = 0,
    max_chars_per_source: int = 6000,
) -> dict:
    request_id = uuid4().hex

    async def run():
        request = ReadWebFragmentsRequest(
            bundle_url=bundle_url,
            expected_bundle_sha256=expected_bundle_sha256,
            bundle_receipt=bundle_receipt,
            source_ids=source_ids,
            start=start,
            max_chars_per_source=max_chars_per_source,
        )
        settings = Settings.from_env()
        async with http_client(settings) as object_client:
            return await read_web_fragments_impl(
                request,
                object_client,
                bundle_receipt_key=settings.bundle_receipt_key,
                request_id=request_id,
                timeout_seconds=settings.request_timeout_seconds,
            )

    return await tool_result(run(), request_id=request_id)


async def sign_snapshot_quotes(
    bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    source_id: str,
    quotes: Annotated[
        list[QuoteSpan | VerbatimQuote],
        Field(min_length=1, max_length=MAX_QUOTE_SPANS),
    ],
) -> dict:
    request_id = uuid4().hex

    async def run():
        request = SignQuotesRequest(
            bundle_url=bundle_url,
            expected_bundle_sha256=expected_bundle_sha256,
            bundle_receipt=bundle_receipt,
            source_id=source_id,
            quotes=[dict(span) for span in quotes],
        )
        settings = Settings.from_env()
        async with http_client(settings) as object_client:
            return await sign_snapshot_quotes_impl(
                request,
                object_client,
                bundle_receipt_key=settings.bundle_receipt_key,
                request_id=request_id,
                timeout_seconds=settings.request_timeout_seconds,
            )

    return await tool_result(run(), request_id=request_id)


async def finalize_news_research(
    brief: NewsResearchBrief,
    decisions: NewsResearchDecisions,
    critique: NewsResearchCritique,
    source_bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    upload_url: str,
    screening: Annotated[
        ScreeningCounts | None,
        Field(
            description="Candidate counts kept and dropped by screening before "
            "the snapshot; omitted when screening did not run."
        ),
    ] = None,
) -> dict:
    request_id = uuid4().hex

    async def run():
        settings = Settings.from_env()
        async with http_client(settings) as object_client:
            return await finalize_news_research_impl(
                brief=brief,
                decisions=decisions,
                critique=critique,
                source_bundle_url=source_bundle_url,
                expected_bundle_sha256=expected_bundle_sha256,
                bundle_receipt=bundle_receipt,
                upload_url=upload_url,
                client=object_client,
                bundle_receipt_key=settings.bundle_receipt_key,
                screening=screening,
                request_id=request_id,
                timeout_seconds=settings.request_timeout_seconds,
            )

    result = await tool_result(run(), request_id=request_id)
    log_outcome(
        "NEWS_FINALIZE",
        result,
        "uploaded",
        kind="research",
        publications=result.get("publication_count"),
        events=result.get("event_count"),
        sha256=result.get("sha256"),
    )
    return result


def register_web_broad_tools(mcp: FastMCP) -> None:
    mcp.add_middleware(InputValidationMiddleware())
    mcp.tool(name="discover_web_sources")(discover_web_sources)
    mcp.tool(name="snapshot_web_sources")(snapshot_web_sources)
    mcp.tool(name="read_web_snapshot")(read_web_snapshot)
    mcp.tool(name="sign_snapshot_quotes", description=SIGN_QUOTES_DESCRIPTION)(
        sign_snapshot_quotes
    )
    mcp.tool(name="finalize_news_research")(finalize_news_research)
