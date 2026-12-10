import hashlib
import json

import httpx
import pytest
from news_test_support import approved_brief, bundle_bytes, plan, reviewed_decisions

from app.errors import ToolFailure
from app.news.research_result import finalize_news_research_impl
from app.query_plan import query_plan_sha256
from app.web_source_receipts import issue_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"


def broad_bundle(plan_sha=None, matched=("q01", "q03"), drop_plan_keys=False):
    bundle = json.loads(bundle_bytes())
    for source in bundle["sources"]:
        source["matched_query_ids"] = list(matched)
    if plan_sha is not None:
        bundle["query_plan_sha256"] = plan_sha
    if drop_plan_keys:
        for key in ("query_plan_sha256", "discovery_request_id", "discovery_stats"):
            del bundle[key]
    return json.dumps(
        bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


class Transport:
    def __init__(self, bundle):
        self.bundle = bundle
        self.requests = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request):
        self.requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=self.bundle)
        return httpx.Response(200)

    def stored(self):
        return json.loads(next(r.content for r in self.requests if r.method == "PUT"))

    async def finalize(self, brief=None, decisions=None, critique=None):
        checksum = hashlib.sha256(self.bundle).hexdigest()
        async with self.client:
            return await finalize_news_research_impl(
                brief=approved_brief() if brief is None else brief,
                decisions=reviewed_decisions() if decisions is None else decisions,
                critique=(
                    {"correction_cycle": 0, "notes": []}
                    if critique is None
                    else critique
                ),
                source_bundle_url="https://objects.test/source-bundle",
                expected_bundle_sha256=checksum,
                bundle_receipt=issue_bundle_receipt(checksum, KEY),
                upload_url="https://objects.test/news-result",
                client=self.client,
                bundle_receipt_key=KEY,
            )


@pytest.mark.asyncio
async def test_result_has_schema_two_plan_and_discovery_counts():
    transport = Transport(broad_bundle())
    result = await transport.finalize()
    stored = transport.stored()
    assert stored["schema_version"] == 2
    assert stored["brief"]["query_plan"] == {**plan(), "time_slices": "quarter"}
    discovery = stored["discovery"]
    assert discovery["plan_sha256"] == query_plan_sha256(plan())
    assert discovery["request_id"] == "disc-1"
    assert (
        discovery["query_count"],
        discovery["raw_rows"],
        discovery["candidates"],
    ) == (6, 12, 7)
    assert (
        discovery["saved"],
        discovery["extraction_failed"],
        discovery["included"],
        discovery["events"],
    ) == (2, 0, 2, 1)
    by_id = {row["id"]: row for row in discovery["per_query"]}
    assert (by_id["q01"]["rows"], by_id["q01"]["saved"], by_id["q01"]["included"]) == (
        5,
        2,
        2,
    )
    assert (
        by_id["q02"]["failed"] == "PROVIDER_UNAVAILABLE" and by_id["q02"]["saved"] == 0
    )
    assert by_id["q04"] == {
        "id": "q04",
        "text": "query four",
        "language": "ru",
        "subtopic": "production-modeling",
        "domain_group": None,
        "rows": 0,
        "failed": None,
        "saved": 0,
        "included": 0,
    }
    assert discovery["per_domain_group"] == [
        {"group": "ru-industry-media", "saved": 2, "included": 2}
    ]
    assert result.publication_count == 2 and result.event_count == 1


@pytest.mark.asyncio
async def test_unknown_matched_query_id_is_ignored():
    transport = Transport(broad_bundle(matched=("q01", "q99")))
    await transport.finalize()
    assert {row["id"] for row in transport.stored()["discovery"]["per_query"]} == {
        f"q0{n}" for n in range(1, 7)
    }


@pytest.mark.asyncio
async def test_all_excluded_gives_zero_included():
    decisions = reviewed_decisions()
    for publication in decisions["publications"]:
        publication.update(decision="exclude", evidence=[])
    decisions["events"] = []
    transport = Transport(broad_bundle())
    await transport.finalize(decisions=decisions)
    discovery = transport.stored()["discovery"]
    assert (discovery["included"], discovery["events"]) == (0, 0)


@pytest.mark.asyncio
async def test_plan_hash_mismatch_is_rejected_without_upload():
    transport = Transport(broad_bundle(plan_sha="e" * 64))
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize()
    assert caught.value.code == "NEWS_BRIEF_MISMATCH"
    assert [r.method for r in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_bundle_without_plan_keys_is_rejected():
    transport = Transport(broad_bundle(drop_plan_keys=True))
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize()
    assert caught.value.code == "NEWS_BRIEF_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutate",
    [
        lambda brief: brief.pop("query_plan"),
        lambda brief: brief["query_plan"]["queries"].pop(),
        lambda brief: brief["query_plan"].update(extra=1),
    ],
)
async def test_brief_without_valid_plan_is_rejected_before_download(mutate):
    brief = approved_brief()
    mutate(brief)
    transport = Transport(broad_bundle())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(brief=brief)
    assert caught.value.code == "NEWS_SCHEMA_INVALID"
    assert transport.requests == []


@pytest.mark.asyncio
async def test_query_mismatch_still_rejected():
    brief = approved_brief()
    brief["query"] = "polymer EOR pilot"
    transport = Transport(broad_bundle())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(brief=brief)
    assert caught.value.code == "NEWS_BRIEF_MISMATCH"


@pytest.mark.asyncio
async def test_existing_rules_still_apply_to_research_result():
    decisions = reviewed_decisions()
    decisions["publications"][0]["evidence"] = [{"quote": "invented claim"}]
    transport = Transport(broad_bundle())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions=decisions)
    assert caught.value.code == "NEWS_EVIDENCE_INVALID"


@pytest.mark.asyncio
async def test_snapshot_failure_codes_and_details_reach_the_result():
    failures = [
        {"url": "https://failed.test/a", "code": "PROVIDER_RESPONSE_INVALID"},
        {
            "url": "https://failed.test/b",
            "code": "PROVIDER_TIMEOUT",
            "detail": "snapshot budget exceeded",
        },
        {"url": "https://failed.test/c", "code": "SOURCE_TOO_LARGE", "detail": "x"},
    ]
    bundle = json.loads(broad_bundle())
    bundle["failures"] = failures
    transport = Transport(json.dumps(bundle).encode())
    await transport.finalize()
    stored = transport.stored()
    assert stored["source_bundle"]["failures"] == failures
    assert stored["discovery"]["extraction_failed"] == 3
