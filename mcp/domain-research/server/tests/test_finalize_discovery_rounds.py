import json

import httpx
import pytest
from test_finalize_news_research import Transport, broad_bundle, plan
from test_web_snapshot import Transports, evidence_for, snapshot

from app.discovery_receipts import issue_stats_receipt
from app.errors import ToolFailure
from app.query_plan import query_plan_sha256
from app.web_snapshot import SnapshotRequest

KEY = "test-bundle-receipt-key-000000000000"


def query_row(query_id, rows, failed=None, slices=1):
    return {
        "id": query_id,
        "rows": rows,
        "new_rows": rows,
        "failed": failed,
        "slices": slices,
        "slice_failures": {failed: slices} if failed else {},
    }


def round_stats(raw_rows, unique_rows, queries):
    return {
        "raw_rows": raw_rows,
        "unique_rows": unique_rows,
        "dropped_out_of_window": 1,
        "returned": unique_rows,
        "queries": queries,
    }


FIRST = round_stats(
    12, 7, [query_row("q01", 5), query_row("q02", 0, "PROVIDER_UNAVAILABLE")]
)
SECOND = round_stats(
    4, 3, [query_row("q01", 4, slices=4), query_row("q02", 3), query_row("q07", 2)]
)


def bundle_with(rounds):
    bundle = json.loads(broad_bundle())
    bundle["discovery_rounds"] = rounds
    if isinstance(rounds, list) and rounds and isinstance(rounds[0], dict):
        bundle["discovery_stats"] = rounds[0].get("stats")
    return json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()


def two_rounds(second=SECOND):
    sha = query_plan_sha256(plan())
    return [
        {"request_id": "disc-1", "plan_sha256": sha, "stats": FIRST},
        {"request_id": "disc-2", "plan_sha256": sha, "stats": second},
    ]


async def discovery_of(bundle):
    transport = Transport(bundle)
    await transport.finalize()
    return transport.stored()["discovery"]


@pytest.mark.asyncio
async def test_each_round_is_reported_with_its_own_counts():
    discovery = await discovery_of(bundle_with(two_rounds()))
    assert [
        {key: item[key] for key in ("request_id", "raw_rows", "unique_rows")}
        for item in discovery["rounds"]
    ] == [
        {"request_id": "disc-1", "raw_rows": 12, "unique_rows": 7},
        {"request_id": "disc-2", "raw_rows": 4, "unique_rows": 3},
    ]
    assert discovery["rounds"][1]["returned"] == 3
    assert discovery["rounds"][1]["dropped_out_of_window"] == 1
    assert discovery["rounds"][1]["per_query"][0] == {
        "id": "q01",
        "rows": 4,
        "new_rows": 4,
        "failed": None,
        "slices": 4,
    }


@pytest.mark.asyncio
async def test_top_level_counts_stay_those_of_the_first_round():
    discovery = await discovery_of(bundle_with(two_rounds()))
    assert (
        discovery["request_id"],
        discovery["raw_rows"],
        discovery["candidates"],
    ) == (
        "disc-1",
        12,
        7,
    )


@pytest.mark.asyncio
async def test_per_query_adds_rows_of_a_query_seen_in_several_rounds():
    discovery = await discovery_of(bundle_with(two_rounds()))
    by_id = {row["id"]: row for row in discovery["per_query"]}
    assert (by_id["q01"]["rows"], by_id["q01"]["failed"]) == (9, None)
    assert (by_id["q02"]["rows"], by_id["q02"]["failed"]) == (3, None)
    assert "q07" not in by_id


@pytest.mark.asyncio
async def test_query_failed_in_every_round_keeps_the_first_rounds_code():
    second = round_stats(0, 0, [query_row("q02", 0, "PROVIDER_TIMEOUT")])
    discovery = await discovery_of(bundle_with(two_rounds(second)))
    by_id = {row["id"]: row for row in discovery["per_query"]}
    assert by_id["q02"]["failed"] == "PROVIDER_UNAVAILABLE"


@pytest.mark.asyncio
async def test_bundle_without_rounds_is_reported_as_one_round():
    discovery = await discovery_of(broad_bundle())
    assert [item["request_id"] for item in discovery["rounds"]] == ["disc-1"]
    assert discovery["rounds"][0]["per_query"][0]["slices"] == 1
    assert discovery["rounds"][0]["plan_sha256"] == query_plan_sha256(plan())


@pytest.mark.asyncio
async def test_each_round_records_the_plan_it_ran():
    rounds = two_rounds()
    rounds[1]["plan_sha256"] = "d" * 64
    discovery = await discovery_of(bundle_with(rounds))
    assert [item["plan_sha256"] for item in discovery["rounds"]] == [
        query_plan_sha256(plan()),
        "d" * 64,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rounds",
    [
        [],
        "rounds",
        [{"request_id": "disc-1", "stats": {"raw_rows": 1}}],
        [{"stats": FIRST}],
        [{"request_id": "disc-1", "stats": FIRST}, "disc-2"],
    ],
)
async def test_malformed_rounds_in_the_bundle_are_rejected(rounds):
    transport = Transport(bundle_with(rounds))
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize()
    assert caught.value.code == "SOURCE_BUNDLE_INVALID"


PAGES = {"https://source.test/a": "2026-09-10", "https://source.test/b": "2026-09-11"}


class ReportTransports(Transports):
    def _extract(self, http_request):
        urls = json.loads(http_request.content)["urls"]
        self.extract_requests.append(urls)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": url,
                        "raw_content": "Field trial improved oil recovery.",
                        "title": "Report",
                        "published_date": PAGES[url],
                    }
                    for url in urls
                ]
            },
        )


@pytest.mark.asyncio
async def test_two_round_snapshot_finalizes_with_both_rounds():
    sha = query_plan_sha256(plan())
    rounds = [
        {
            "request_id": request_id,
            "stats": stats,
            "stats_receipt": issue_stats_receipt(request_id, sha, stats, KEY),
        }
        for request_id, stats in (("disc-1", FIRST), ("disc-2", SECOND))
    ]
    evidence = evidence_for(
        ["https://source.test/a"], "disc-1", PAGES["https://source.test/a"]
    )
    evidence += evidence_for(
        ["https://source.test/b"], "disc-2", PAGES["https://source.test/b"]
    )
    transports = ReportTransports()
    await snapshot(
        transports,
        SnapshotRequest(
            search_evidence=evidence,
            upload_url="https://objects.test/bundle",
            query="polymer flooding",
            query_plan_sha256=sha,
            discovery_rounds=rounds,
            requested_at="2026-09-26T08:30:00+00:00",
        ),
    )
    discovery = await discovery_of(transports.uploads[0])
    assert [item["request_id"] for item in discovery["rounds"]] == ["disc-1", "disc-2"]
    assert discovery["saved"] == 2
