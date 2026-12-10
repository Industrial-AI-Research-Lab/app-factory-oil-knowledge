import hashlib
import json

import httpx
import pytest
from test_web_snapshot import evidence_for, request, snapshot, urls
from test_web_snapshot_failures import ScriptedTransports, page, pages

from app.errors import ToolFailure
from app.saved_bundle import parse_saved_bundle
from app.web_source_receipts import issue_bundle_receipt
from app.web_sources import ReadWebFragmentsRequest, read_web_fragments_impl

KEY = "test-bundle-receipt-key-000000000000"


def broad_bundle(count):
    sources = []
    for index in range(count):
        url = f"https://x.test/{index}"
        sources.append(
            {
                "source_id": hashlib.sha256(url.encode()).hexdigest(),
                "url": url,
                "title": f"t{index}",
                "published_date": None,
                "text": f"Body {index}",
                "matched_query_ids": ["q01"],
            }
        )
    return json.dumps(
        {
            "schema_version": 1,
            "created_at": "2026-09-25T10:00:00+00:00",
            "query": "digital twin",
            "sources": sources,
            "failures": [],
            "query_plan_sha256": "c" * 64,
            "discovery_request_id": "disc-1",
            "discovery_stats": {"raw_rows": count},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


async def read(payload, source_ids):
    checksum = hashlib.sha256(payload).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=payload)
        )
    ) as client:
        return await read_web_fragments_impl(
            ReadWebFragmentsRequest(
                bundle_url="https://objects.test/bundle",
                expected_bundle_sha256=checksum,
                bundle_receipt=issue_bundle_receipt(checksum, KEY),
                source_ids=source_ids,
            ),
            client,
            bundle_receipt_key=KEY,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [21, 160])
async def test_snapshot_reader_reads_large_bundles(count):
    payload = broad_bundle(count)
    ids = [source["source_id"] for source in json.loads(payload)["sources"][:20]]
    result = await read(payload, ids)
    assert [fragment.text for fragment in result.fragments][:2] == ["Body 0", "Body 1"]
    assert len(result.fragments) == 20


@pytest.mark.asyncio
async def test_snapshot_reader_still_rejects_bundle_above_its_own_limit():
    payload = broad_bundle(161)
    source_id = json.loads(payload)["sources"][0]["source_id"]
    with pytest.raises(ToolFailure) as caught:
        await read(payload, [source_id])
    assert caught.value.code == "SOURCE_BUNDLE_INVALID"


@pytest.mark.asyncio
async def test_partial_snapshot_with_per_url_failures_is_readable_and_loadable():
    moved = "https://x.test/1"
    transports = ScriptedTransports(
        lambda index, chunk: (
            pages(chunk, **{moved: page("https://y.test/moved")})
            if index == 0
            else httpx.Response(500, json={})
        )
    )
    saved = await snapshot(transports, request(evidence_for(urls(25))))
    payload = transports.uploads[0]
    result = await read(payload, saved.source_ids[:2])
    assert [fragment.source_id for fragment in result.fragments] == saved.source_ids[:2]
    assert {item["code"] for item in parse_saved_bundle(payload)["failures"]} == {
        "PROVIDER_RESPONSE_INVALID",
        "PROVIDER_UNAVAILABLE",
    }
