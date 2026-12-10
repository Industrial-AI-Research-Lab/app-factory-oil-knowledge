import pytest
from discovery_test_support import (
    KEY,
    TEXTS,
    discover,
    plan,
    plan_payload,
    row,
)

from app.discovery_receipts import verify_discovery_receipt, verify_stats_receipt
from app.errors import ToolFailure
from app.query_plan import query_plan_sha256
from app.search_evidence import verify_search_evidence
from app.web_discovery import (
    DiscoveryRequest,
    discovery_request,
)


@pytest.mark.asyncio
async def test_candidates_merge_by_url_and_rank_by_query_hits_then_score():
    result, _ = await discover(
        {
            "query 1": {
                "results": [row("https://x.test/a", 0.9), row("https://x.test/b", 0.2)]
            },
            "query 2": {
                "results": [row("https://x.test/b", 0.8), row("https://x.test/c", 0.1)]
            },
        }
    )
    urls = [candidate.url for candidate in result.candidates]
    assert urls == ["https://x.test/b", "https://x.test/a", "https://x.test/c"]
    assert result.candidates[0].matched_query_ids == ["q01", "q02"]
    assert result.candidates[0].best_score == 0.8
    assert result.stats.raw_rows == 4
    assert result.stats.unique_rows == 3
    assert [item.model_dump() for item in result.stats.queries][:2] == [
        {
            "id": "q01",
            "rows": 2,
            "new_rows": 2,
            "failed": None,
            "slices": 1,
            "slice_failures": {},
        },
        {
            "id": "q02",
            "rows": 2,
            "new_rows": 1,
            "failed": None,
            "slices": 1,
            "slice_failures": {},
        },
    ]


@pytest.mark.asyncio
async def test_fragment_variant_merges_but_non_tracking_parameter_stays_separate():
    result, _ = await discover(
        {
            "query 1": {
                "results": [row("https://x.test/a#top"), row("https://x.test/a?utm=1")]
            },
            "query 2": {"results": [row("https://x.test/a")]},
        }
    )
    assert sorted(candidate.url for candidate in result.candidates) == [
        "https://x.test/a",
        "https://x.test/a?utm=1",
    ]


@pytest.mark.asyncio
async def test_window_drops_dated_outside_and_keeps_undated_as_unknown():
    result, transport = await discover(
        {
            "query 1": {
                "results": [
                    row("https://x.test/in", published="2026-09-05"),
                    row("https://x.test/out", published="2026-01-05"),
                    row("https://x.test/none", published=None),
                ]
            }
        },
        start_date="2026-09-01",
        end_date="2026-09-30",
    )
    statuses = {candidate.url: candidate.date_status for candidate in result.candidates}
    assert statuses == {
        "https://x.test/in": "in_window",
        "https://x.test/none": "unknown",
    }
    assert result.stats.dropped_out_of_window == 1
    assert transport.requests[0]["filter_by_published_date"] is False
    assert transport.requests[0]["max_results"] == 20


@pytest.mark.asyncio
async def test_without_period_every_row_is_kept():
    result, _ = await discover(
        {
            "query 1": {
                "results": [
                    row("https://x.test/a", published=None),
                    row("https://x.test/b", published="2020-01-01"),
                ]
            }
        }
    )
    assert len(result.candidates) == 2
    assert result.stats.dropped_out_of_window == 0


@pytest.mark.asyncio
async def test_failed_query_is_reported_and_others_still_return():
    result, _ = await discover(
        {"query 1": 500, "query 2": {"results": [row("https://x.test/a")]}}
    )
    by_id = {item.id: item for item in result.stats.queries}
    assert by_id["q01"].failed == "PROVIDER_UNAVAILABLE"
    assert by_id["q02"].failed is None
    assert [candidate.url for candidate in result.candidates] == ["https://x.test/a"]


@pytest.mark.asyncio
async def test_malformed_query_response_marks_only_that_query_failed():
    result, _ = await discover(
        {
            "query 1": {"results": [{"bad": "row"}]},
            "query 2": {"results": [row("https://x.test/a")]},
        }
    )
    by_id = {item.id: item for item in result.stats.queries}
    assert by_id["q01"].failed == "PROVIDER_RESPONSE_INVALID"
    assert len(result.candidates) == 1


@pytest.mark.asyncio
async def test_every_query_failing_reports_provider_failed_with_most_common_code():
    responses = {text: 500 for text in TEXTS} | {"query 1": 400}
    with pytest.raises(ToolFailure) as caught:
        await discover(responses)
    assert caught.value.code == "PROVIDER_FAILED"
    assert caught.value.detail == "PROVIDER_UNAVAILABLE"
    assert caught.value.as_result()["error"]["detail"] == "PROVIDER_UNAVAILABLE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code"), [(401, "PROVIDER_AUTH"), (429, "PROVIDER_RATE_LIMIT")]
)
async def test_every_query_failing_on_auth_or_quota_keeps_that_code(status, code):
    with pytest.raises(ToolFailure) as caught:
        await discover({text: status for text in TEXTS})
    assert caught.value.code == code


@pytest.mark.asyncio
async def test_queries_answering_with_no_rows_are_not_a_failure():
    result, _ = await discover({})
    assert result.candidates == []
    assert all(item.failed is None for item in result.stats.queries)


@pytest.mark.asyncio
async def test_max_candidates_caps_and_stats_count_returned():
    result, _ = await discover(
        {"query 1": {"results": [row(f"https://x.test/{n}") for n in range(5)]}},
        max_candidates=1,
    )
    assert len(result.candidates) == 1
    assert result.stats.returned == 1
    assert result.stats.unique_rows == 5


def test_max_candidates_defaults_to_four_hundred():
    assert DiscoveryRequest(plan=plan()).max_candidates == 400


@pytest.mark.parametrize("value", [0, 401, True, "5", "x", None])
def test_max_candidates_outside_bounds_is_rejected_with_its_path(value):
    with pytest.raises(ToolFailure) as caught:
        discovery_request({"query_plan": plan_payload(), "max_candidates": value})
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.max_candidates"


def test_max_candidates_at_the_cap_is_accepted():
    request = discovery_request({"query_plan": plan_payload(), "max_candidates": 400})
    assert request.max_candidates == 400


def test_reversed_period_is_rejected_with_its_path():
    with pytest.raises(ToolFailure) as caught:
        discovery_request(
            {
                "query_plan": plan_payload(),
                "start_date": "2026-09-30",
                "end_date": "2026-09-01",
            }
        )
    assert caught.value.path == "$.start_date"


@pytest.mark.asyncio
async def test_domains_are_sent_per_query_and_exclusions_globally():
    _, transport = await discover(
        {},
        plan=plan(domains={"query 1": ["neftegaz.ru"]}),
        exclude_domains=["spam.test"],
    )
    sent = {request["query"]: request for request in transport.requests}
    assert sent["query 1"]["include_domains"] == ["neftegaz.ru"]
    assert sent["query 2"]["include_domains"] == []
    assert all(
        request["exclude_domains"] == ["spam.test"] for request in transport.requests
    )


def test_query_domain_overlapping_exclusion_is_rejected_with_its_path():
    with pytest.raises(ToolFailure) as caught:
        DiscoveryRequest(
            plan=plan(domains={"query 4": ["Spam.test"]}),
            exclude_domains=["spam.TEST"],
        )
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.query_plan.queries[3].include_domains"


@pytest.mark.asyncio
async def test_receipts_bind_request_source_queries_and_stats():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a")]},
            "query 2": {"results": [row("https://x.test/a")]},
        }
    )
    candidate = result.candidates[0].model_dump(mode="json")
    verify_search_evidence(
        {
            key: candidate[key]
            for key in ("source_id", "url", "published_date", "search_receipt")
        }
        | {"request_id": "disc-1"},
        KEY,
    )
    verify_discovery_receipt({**candidate, "request_id": "disc-1"}, KEY)
    with pytest.raises(ToolFailure):
        verify_discovery_receipt(
            {**candidate, "request_id": "disc-1", "matched_query_ids": ["q01"]}, KEY
        )
    verify_stats_receipt(
        "disc-1",
        query_plan_sha256(plan()),
        result.stats.model_dump(mode="json"),
        result.stats_receipt,
        KEY,
    )
    assert result.plan_sha256 == query_plan_sha256(plan())


@pytest.mark.asyncio
async def test_same_query_duplicate_url_counts_the_query_once():
    result, _ = await discover(
        {
            "query 1": {
                "results": [
                    row("https://x.test/a#top"),
                    row("https://x.test/a"),
                ]
            }
        }
    )
    assert result.candidates[0].matched_query_ids == ["q01"]
    assert result.stats.raw_rows == 2
    assert result.stats.unique_rows == 1


@pytest.mark.asyncio
async def test_snippet_is_truncated_to_600_chars():
    result, _ = await discover(
        {"query 1": {"results": [row("https://x.test/a", content="x" * 2000)]}}
    )
    assert len(result.candidates[0].snippet) == 600
