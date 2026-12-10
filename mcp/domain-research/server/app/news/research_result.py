from __future__ import annotations

from collections import defaultdict

import httpx

from ..errors import ToolFailure
from ..query_plan import query_plan_sha256
from ..saved_bundle import load_saved_bundle
from ..web_snapshot import MAX_SNAPSHOT_BUNDLE_BYTES
from . import FinalizeNewsResult
from .cards import canonical_cards
from .discovery_rounds import bundle_rounds, count, query_totals, round_summary
from .receipted_quotes import verified_quotes
from .research_models import ScreeningCounts, validate_news_research_inputs
from .result import (
    assemble_news_result,
    canonical_values,
    index_sources,
    upload_news_result,
)
from .validation import NewsBrief


def discovery_summary(
    plan: dict,
    bundle: dict,
    sources: dict[str, dict],
    decisions: dict,
    event_count: int,
    screening: ScreeningCounts | None = None,
) -> dict:
    rounds = bundle_rounds(bundle)
    first = rounds[0]
    included = {
        item["source_id"]
        for item in decisions["publications"]
        if item["decision"] == "include"
    }
    by_query = query_totals(rounds)
    per_query = []
    groups = sorted(
        {q["domain_group"] for q in plan["queries"] if q["domain_group"] is not None}
    )
    group_saved: dict[str, set[str]] = defaultdict(set)
    group_included: dict[str, set[str]] = defaultdict(set)
    for query in plan["queries"]:
        saved = [
            source
            for source in sources.values()
            if query["id"] in source.get("matched_query_ids", [])
        ]
        hits = {
            source["source_id"] for source in saved if source["source_id"] in included
        }
        row = by_query.get(query["id"], {})
        per_query.append(
            {
                "id": query["id"],
                "text": query["text"],
                "language": query["language"],
                "subtopic": query["subtopic"],
                "domain_group": query["domain_group"],
                "rows": row.get("rows", 0),
                "failed": row.get("failed"),
                "saved": len(saved),
                "included": len(hits),
            }
        )
        if query["domain_group"] is not None:
            group_saved[query["domain_group"]].update(s["source_id"] for s in saved)
            group_included[query["domain_group"]].update(hits)
    return {
        "plan_sha256": bundle["query_plan_sha256"],
        "request_id": first["request_id"],
        "catalog_version": plan["catalog_version"],
        "query_count": len(plan["queries"]),
        "raw_rows": count(first["stats"], "raw_rows"),
        "candidates": count(first["stats"], "unique_rows"),
        "saved": len(sources),
        "extraction_failed": len(bundle["failures"]),
        "included": len(included),
        "events": event_count,
        "per_query": per_query,
        "per_domain_group": [
            {
                "group": group,
                "saved": len(group_saved[group]),
                "included": len(group_included[group]),
            }
            for group in groups
        ],
        "returned": sum(count(item["stats"], "returned") for item in rounds),
        "dropped_out_of_window": sum(
            count(item["stats"], "dropped_out_of_window") for item in rounds
        ),
        "screened_selected": None if screening is None else screening.selected,
        "screened_rejected": None if screening is None else screening.rejected,
        "rounds": [round_summary(item, bundle["query_plan_sha256"]) for item in rounds],
    }


async def finalize_news_research_impl(
    *,
    brief: object,
    decisions: object,
    critique: object,
    source_bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    upload_url: str,
    client: httpx.AsyncClient,
    bundle_receipt_key: str | bytes,
    screening: object = None,
    max_bundle_bytes: int = MAX_SNAPSHOT_BUNDLE_BYTES,
    timeout_seconds: float = 120,
    request_id: str = "-",
) -> FinalizeNewsResult:
    parsed_brief, parsed_decisions, parsed_critique, parsed_screening = (
        validate_news_research_inputs(brief, decisions, critique, screening)
    )
    plan_value = parsed_brief.query_plan.model_dump(mode="json")
    legacy_brief = NewsBrief.model_validate(
        parsed_brief.model_dump(mode="json", exclude={"query_plan"})
    )
    brief_value, decisions_value, critique_value = canonical_values(
        legacy_brief, parsed_decisions, parsed_critique
    )
    cards_value = decisions_value.pop("cards")
    bundle = await load_saved_bundle(
        client,
        source_bundle_url,
        expected_bundle_sha256,
        bundle_receipt,
        bundle_receipt_key=bundle_receipt_key,
        max_bundle_bytes=max_bundle_bytes,
        timeout_seconds=timeout_seconds,
        request_id=request_id,
        tag="NEWS_FINALIZE",
        operation="finalize",
    )
    sources, failures = index_sources(bundle, brief_value["query"])
    if bundle.get("query_plan_sha256") != query_plan_sha256(parsed_brief.query_plan):
        raise ToolFailure(
            "NEWS_BRIEF_MISMATCH", "Saved snapshot belongs to another query plan"
        )
    cards = canonical_cards(cards_value, sources)
    proved = verified_quotes(
        parsed_decisions.model_dump(mode="json"), sources, bundle_receipt_key
    )
    value = assemble_news_result(
        brief_value,
        decisions_value,
        critique_value,
        sources,
        failures,
        expected_bundle_sha256,
        bundle_receipt,
        bundle_receipt_key,
        verified_quotes=proved,
    )
    value["schema_version"] = 2
    value["brief"] = {**brief_value, "query_plan": plan_value}
    value["cards"] = cards
    value["statistics"]["card_count"] = len(cards)
    value["discovery"] = discovery_summary(
        plan_value,
        bundle,
        sources,
        decisions_value,
        len(value["events"]),
        parsed_screening,
    )
    return await upload_news_result(value, upload_url, client, request_id=request_id)
