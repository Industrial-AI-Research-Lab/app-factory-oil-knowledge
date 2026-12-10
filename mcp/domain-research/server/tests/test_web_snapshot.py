import hashlib
import json

import httpx
import pytest

from app.discovery_receipts import issue_discovery_receipt, issue_stats_receipt
from app.errors import ToolFailure
from app.search_evidence import issue_search_receipt
from app.web_snapshot import SnapshotRequest, snapshot_web_sources_impl
from app.web_source_receipts import verify_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"
PLAN_SHA = "c" * 64
STATS = {
    "raw_rows": 1,
    "unique_rows": 1,
    "dropped_out_of_window": 0,
    "returned": 1,
    "queries": [],
}


def evidence_for(urls, request_id="disc-1", published="2026-09-05"):
    items = []
    for url in urls:
        source_id = hashlib.sha256(url.encode()).hexdigest()
        base = {
            "request_id": request_id,
            "source_id": source_id,
            "url": url,
            "published_date": published,
        }
        items.append(
            {
                **base,
                "search_receipt": issue_search_receipt(base, KEY),
                "matched_query_ids": ["q01"],
                "discovery_receipt": issue_discovery_receipt(
                    request_id, source_id, ["q01"], KEY
                ),
            }
        )
    return items


def request(evidence, **overrides):
    values = {
        "search_evidence": evidence,
        "upload_url": "https://objects.test/bundle",
        "query": "digital twin",
        "query_plan_sha256": PLAN_SHA,
        "discovery_rounds": [
            {
                "request_id": "disc-1",
                "stats": STATS,
                "stats_receipt": issue_stats_receipt("disc-1", PLAN_SHA, STATS, KEY),
            }
        ],
        "requested_at": "2026-09-26T08:30:00+00:00",
    }
    values.update(overrides)
    return SnapshotRequest(**values)


class Transports:
    def __init__(self, failing_chunks=(), failing_urls=(), auth_failing_chunks=()):
        self.failing_chunks = set(failing_chunks)
        self.failing_urls = set(failing_urls)
        self.auth_failing_chunks = set(auth_failing_chunks)
        self.extract_requests = []
        self.uploads = []
        self.tavily = httpx.AsyncClient(transport=httpx.MockTransport(self._extract))
        self.objects = httpx.AsyncClient(transport=httpx.MockTransport(self._object))

    def _extract(self, http_request):
        urls = json.loads(http_request.content)["urls"]
        index = len(self.extract_requests)
        self.extract_requests.append(urls)
        if index in self.auth_failing_chunks:
            return httpx.Response(401, json={})
        if index in self.failing_chunks:
            return httpx.Response(500, json={})
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": url, "raw_content": f"Body of {url}", "title": "t"}
                    for url in urls
                    if url not in self.failing_urls
                ],
                "failed_results": [
                    {"url": url} for url in urls if url in self.failing_urls
                ],
            },
        )

    def _object(self, http_request):
        if http_request.method == "PUT":
            self.uploads.append(http_request.content)
            return httpx.Response(200)
        return httpx.Response(200, content=self.uploads[0])


async def snapshot(transports, snapshot_request, **kwargs):
    async with transports.tavily, transports.objects:
        return await snapshot_web_sources_impl(
            snapshot_request,
            transports.tavily,
            transports.objects,
            api_key="test-key",
            bundle_receipt_key=KEY,
            base_url="https://api.tavily.test",
            request_id="snap-1",
            **kwargs,
        )


def urls(count):
    return [f"https://x.test/{index}" for index in range(count)]


@pytest.mark.asyncio
@pytest.mark.parametrize("count, chunks", [(1, 1), (20, 1), (21, 2), (40, 2), (160, 8)])
async def test_urls_are_extracted_in_chunks_of_twenty(count, chunks):
    transports = Transports()
    result = await snapshot(transports, request(evidence_for(urls(count))))
    assert [len(chunk) for chunk in transports.extract_requests] == [20] * (
        count // 20
    ) + ([count % 20] if count % 20 else [])
    assert len(transports.extract_requests) == chunks
    assert len(result.source_ids) == count
    assert result.status == "ok"
    assert result.query_plan_sha256 == PLAN_SHA
    assert result.discovery_request_id == "disc-1"


@pytest.mark.asyncio
async def test_bundle_carries_plan_hash_stats_and_matched_queries():
    transports = Transports()
    result = await snapshot(transports, request(evidence_for(urls(2))))
    bundle = json.loads(transports.uploads[0])
    assert bundle["schema_version"] == 1
    assert bundle["query"] == "digital twin"
    assert bundle["query_plan_sha256"] == PLAN_SHA
    assert bundle["discovery_request_id"] == "disc-1"
    assert bundle["discovery_stats"] == STATS
    source = bundle["sources"][0]
    assert source["matched_query_ids"] == ["q01"]
    assert source["search_published_date"] == "2026-09-05"
    assert source["search_request_id"] == "disc-1"
    assert result.bundle_sha256 == hashlib.sha256(transports.uploads[0]).hexdigest()
    verify_bundle_receipt(result.bundle_sha256, result.bundle_receipt, KEY)


def test_more_than_160_evidence_items_are_rejected():
    with pytest.raises(ToolFailure) as caught:
        request(evidence_for(urls(161)))
    assert caught.value.code == "INPUT_INVALID"
    assert "160" in caught.value.public_message


@pytest.mark.asyncio
async def test_failed_chunk_marks_its_urls_and_keeps_the_rest():
    transports = Transports(failing_chunks={1})
    result = await snapshot(transports, request(evidence_for(urls(40))))
    assert result.status == "partial"
    assert len(result.source_ids) == 20
    assert len(result.failures) == 20
    assert all(item["code"] == "PROVIDER_UNAVAILABLE" for item in result.failures)


@pytest.mark.asyncio
async def test_failed_page_inside_chunk_is_reported_as_failure():
    transports = Transports(failing_urls={"https://x.test/1"})
    result = await snapshot(transports, request(evidence_for(urls(3))))
    assert [item["url"] for item in result.failures] == ["https://x.test/1"]
    assert len(result.source_ids) == 2


@pytest.mark.asyncio
async def test_every_chunk_failing_raises_without_upload():
    transports = Transports(failing_chunks={0, 1})
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(evidence_for(urls(25))))
    assert caught.value.code == "EXTRACTION_ALL_FAILED"
    assert transports.uploads == []


@pytest.mark.asyncio
async def test_provider_auth_failure_propagates_without_upload():
    transports = Transports(auth_failing_chunks={0})
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(evidence_for(urls(3))))
    assert caught.value.code == "PROVIDER_AUTH"
    assert len(transports.extract_requests) == 1
    assert transports.uploads == []


@pytest.mark.asyncio
async def test_empty_evidence_saves_signed_empty_snapshot_with_stats():
    transports = Transports()
    result = await snapshot(transports, request([]))
    bundle = json.loads(transports.uploads[0])
    assert bundle["sources"] == [] and bundle["failures"] == []
    assert bundle["discovery_stats"] == STATS
    assert transports.extract_requests == []
    assert result.source_ids == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutate",
    [
        lambda items: items[0].update(matched_query_ids=["q02"]),
        lambda items: items[0].update(discovery_receipt="v1.bad"),
        lambda items: items[0].update(request_id="disc-2"),
        lambda items: items[0].pop("discovery_receipt"),
        lambda items: items[0].update(extra="field"),
        lambda items: items.append(dict(items[0])),
        lambda items: items[0].update(published_date="2026-09-06"),
    ],
)
async def test_tampered_evidence_is_rejected_before_any_request(mutate):
    items = evidence_for(urls(2))
    mutate(items)
    transports = Transports()
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(items))
    assert caught.value.code == "INPUT_INVALID"
    assert transports.extract_requests == [] and transports.uploads == []


@pytest.mark.asyncio
async def test_tampered_stats_or_plan_hash_is_rejected():
    stats_transports = Transports()
    with pytest.raises(ToolFailure):
        await snapshot(
            stats_transports,
            request(
                evidence_for(urls(1)),
                discovery_rounds=[
                    {
                        "request_id": "disc-1",
                        "stats": {**STATS, "raw_rows": 9},
                        "stats_receipt": issue_stats_receipt(
                            "disc-1", PLAN_SHA, STATS, KEY
                        ),
                    }
                ],
            ),
        )
    plan_transports = Transports()
    with pytest.raises(ToolFailure):
        await snapshot(
            plan_transports, request(evidence_for(urls(1)), query_plan_sha256="d" * 64)
        )
    assert (
        stats_transports.extract_requests == []
        and plan_transports.extract_requests == []
    )


@pytest.mark.asyncio
async def test_oversized_bundle_is_rejected_before_upload():
    transports = Transports()
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(evidence_for(urls(3))), max_bundle_bytes=200)
    assert caught.value.code == "SOURCE_TOO_LARGE"
    assert transports.uploads == []


@pytest.mark.parametrize(
    "overrides, expected_code",
    [
        ({"query": ""}, "INPUT_INVALID"),
        ({"query": "q" * 401}, "INPUT_INVALID"),
        ({"query_plan_sha256": "xyz"}, "INPUT_INVALID"),
        ({"discovery_rounds": []}, "INPUT_INVALID"),
        ({"discovery_rounds": "rounds"}, "INPUT_INVALID"),
        ({"requested_at": None}, "INPUT_INVALID"),
        ({"extract_depth": "deep"}, "INPUT_INVALID"),
        ({"upload_url": "ftp://objects.test/bundle"}, "URL_SCHEME_INVALID"),
    ],
)
def test_invalid_request_fields_are_rejected(overrides, expected_code):
    with pytest.raises(ToolFailure) as caught:
        request(evidence_for(urls(1)), **overrides)
    assert caught.value.code == expected_code
