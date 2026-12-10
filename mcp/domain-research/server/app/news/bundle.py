from __future__ import annotations

from ..errors import ToolFailure


def index_sources(
    bundle: dict, expected_query: str
) -> tuple[dict[str, dict], list[dict]]:
    if not isinstance(bundle.get("query"), str):
        raise ToolFailure("SOURCE_BUNDLE_INVALID", "Saved source bundle is invalid")
    if bundle["query"] != expected_query:
        raise ToolFailure(
            "NEWS_BRIEF_MISMATCH", "Saved source bundle belongs to another brief query"
        )
    return {source["source_id"]: source for source in bundle["sources"]}, bundle[
        "failures"
    ]
