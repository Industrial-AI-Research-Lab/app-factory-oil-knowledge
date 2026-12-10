import hashlib

import pytest
from fastmcp import Client
from news_test_support import approved_brief, reviewed_decisions
from test_finalize_discovery_rounds import FIRST, bundle_with, round_stats, two_rounds
from test_finalize_news_research import Transport, broad_bundle

from app.errors import ToolFailure
from app.news.research_result import finalize_news_research_impl
from app.server import mcp
from app.web_source_receipts import issue_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"


async def finalize(bundle, screening=None, **inputs):
    transport = Transport(bundle)
    checksum = hashlib.sha256(bundle).hexdigest()
    async with transport.client:
        await finalize_news_research_impl(
            brief=inputs.get("brief", approved_brief()),
            decisions=inputs.get("decisions", reviewed_decisions()),
            critique=inputs.get("critique", {"correction_cycle": 0, "notes": []}),
            source_bundle_url="https://objects.test/source-bundle",
            expected_bundle_sha256=checksum,
            bundle_receipt=issue_bundle_receipt(checksum, KEY),
            upload_url="https://objects.test/news-result",
            client=transport.client,
            bundle_receipt_key=KEY,
            screening=screening,
        )
    return transport.stored()


async def rejection(**inputs):
    with pytest.raises(ToolFailure) as caught:
        await finalize(broad_bundle(), **inputs)
    return caught.value


@pytest.mark.asyncio
async def test_returned_and_dropped_are_summed_over_rounds():
    discovery = (await finalize(bundle_with(two_rounds())))["discovery"]
    assert (discovery["returned"], discovery["dropped_out_of_window"]) == (10, 2)


@pytest.mark.asyncio
async def test_round_without_the_counters_adds_zero():
    bare = {key: value for key, value in FIRST.items() if key == "queries"}
    rounds = two_rounds(second=round_stats(4, 3, []))
    rounds[0]["stats"] = bare
    discovery = (await finalize(bundle_with(rounds)))["discovery"]
    assert (discovery["returned"], discovery["dropped_out_of_window"]) == (3, 1)


@pytest.mark.asyncio
async def test_screening_counts_reach_discovery():
    stored = await finalize(broad_bundle(), screening={"selected": 40, "rejected": 0})
    discovery = stored["discovery"]
    assert (discovery["screened_selected"], discovery["screened_rejected"]) == (40, 0)


@pytest.mark.asyncio
async def test_screening_absent_leaves_both_counts_null():
    discovery = (await finalize(broad_bundle()))["discovery"]
    assert (discovery["screened_selected"], discovery["screened_rejected"]) == (
        None,
        None,
    )
    assert len(discovery["rounds"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("screening", "path"),
    [
        ({"selected": -1, "rejected": 0}, "$.screening.selected"),
        ({"selected": 1}, "$.screening.rejected"),
        ({"selected": True, "rejected": 0}, "$.screening.selected"),
    ],
)
async def test_malformed_screening_is_named_by_its_path(screening, path):
    failure = await rejection(screening=screening)
    assert (failure.code, failure.path) == ("NEWS_SCHEMA_INVALID", path)


@pytest.mark.asyncio
async def test_schema_error_carries_the_pydantic_message_and_path():
    decisions = reviewed_decisions()
    decisions["publications"][1]["decision"] = "maybe"
    failure = await rejection(decisions=decisions)
    assert failure.path == "$.decisions.publications[1].decision"
    assert "schema version" not in failure.public_message
    assert "'include'" in failure.public_message


@pytest.mark.asyncio
async def test_schema_errors_name_the_argument_they_belong_to():
    brief = approved_brief()
    brief.pop("query")
    assert (await rejection(brief=brief)).path == "$.brief.query"
    critique = {"correction_cycle": 2, "notes": []}
    assert (await rejection(critique=critique)).path == "$.critique.correction_cycle"


async def tool_error(**changes):
    arguments = {
        "brief": approved_brief(),
        "decisions": reviewed_decisions(),
        "critique": {"correction_cycle": 0, "notes": []},
        "source_bundle_url": "https://objects.test/source-bundle",
        "expected_bundle_sha256": "0" * 64,
        "bundle_receipt": "v1." + "A" * 43,
        "upload_url": "https://objects.test/news-result",
        **changes,
    }
    async with Client(mcp) as client:
        result = await client.call_tool(
            "finalize_news_research", arguments, raise_on_error=False
        )
    error = result.structured_content["error"]
    return error["code"], error["path"]


@pytest.mark.asyncio
async def test_tool_reports_the_schema_path_through_the_middleware():
    decisions = reviewed_decisions()
    decisions["publications"][1]["decision"] = "maybe"
    assert await tool_error(decisions=decisions) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.publications[1].decision",
    )


@pytest.mark.asyncio
async def test_tool_checks_screening_in_the_middleware():
    screening = {"selected": 1, "rejected": -2}
    assert await tool_error(screening=screening) == (
        "NEWS_SCHEMA_INVALID",
        "$.screening.rejected",
    )
