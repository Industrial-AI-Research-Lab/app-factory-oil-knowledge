import json

import httpx
import pytest
from test_web_snapshot import Transports, evidence_for, snapshot, urls
from test_web_snapshot_rounds import discovery_round, rounds_request

from app.errors import ToolFailure


class ReversedTransports(Transports):
    def _extract(self, http_request):
        payload = json.loads(super()._extract(http_request).content)
        payload["results"].reverse()
        payload["failed_results"].reverse()
        return httpx.Response(200, json=payload)


def v2_request(evidence, **overrides):
    return rounds_request(evidence, [discovery_round("disc-1")], **overrides)


SAVED_AT = "2026-09-26T08:30:00Z"


def shuffled_urls():
    return [f"https://x.test/{name}" for name in ("m", "b", "z", "a", "k")]


@pytest.mark.asyncio
async def test_same_request_twice_uploads_identical_bytes_despite_provider_order():
    failing = {"https://x.test/z", "https://x.test/b"}
    first, second = (
        Transports(failing_urls=failing),
        ReversedTransports(failing_urls=failing),
    )
    first_result = await snapshot(first, v2_request(evidence_for(shuffled_urls())))
    second_result = await snapshot(second, v2_request(evidence_for(shuffled_urls())))
    assert first.uploads == second.uploads
    assert first_result.bundle_sha256 == second_result.bundle_sha256
    assert first_result.bundle_receipt == second_result.bundle_receipt


@pytest.mark.asyncio
async def test_sources_are_ordered_by_source_id_and_failures_by_url():
    transports = Transports(failing_urls={"https://x.test/z", "https://x.test/b"})
    result = await snapshot(transports, v2_request(evidence_for(shuffled_urls())))
    bundle = json.loads(transports.uploads[0])
    source_ids = [source["source_id"] for source in bundle["sources"]]
    assert source_ids == sorted(source_ids) == result.source_ids
    assert [item["url"] for item in bundle["failures"]] == [
        "https://x.test/b",
        "https://x.test/z",
    ]
    assert result.failures == bundle["failures"]


@pytest.mark.asyncio
async def test_bundle_is_dated_at_the_request_time():
    transports = Transports()
    result = await snapshot(transports, v2_request(evidence_for(urls(1))))
    assert json.loads(transports.uploads[0])["created_at"] == SAVED_AT
    assert result.created_at == SAVED_AT


@pytest.mark.asyncio
async def test_both_utc_spellings_of_the_request_time_save_the_same_bytes():
    offset, zulu = Transports(), Transports()
    offset_result = await snapshot(offset, v2_request(evidence_for(urls(2))))
    zulu_result = await snapshot(
        zulu, v2_request(evidence_for(urls(2)), requested_at=SAVED_AT)
    )
    assert offset.uploads == zulu.uploads
    assert offset_result.bundle_sha256 == zulu_result.bundle_sha256


@pytest.mark.asyncio
async def test_empty_evidence_saves_the_same_signed_bundle_twice():
    first, second = Transports(), Transports()
    first_result = await snapshot(first, v2_request([]))
    second_result = await snapshot(second, v2_request([]))
    assert first.uploads == second.uploads
    assert first_result.bundle_receipt == second_result.bundle_receipt
    assert json.loads(first.uploads[0])["sources"] == []


@pytest.mark.asyncio
async def test_input_digest_is_saved_and_returned():
    transports = Transports()
    result = await snapshot(transports, v2_request(evidence_for(urls(2))))
    assert len(result.input_digest) == 64
    assert json.loads(transports.uploads[0])["input_digest"] == result.input_digest


async def digest(snapshot_request):
    return (await snapshot(Transports(), snapshot_request)).input_digest


@pytest.mark.asyncio
async def test_input_digest_ignores_the_upload_target():
    evidence = evidence_for(urls(3))
    assert await digest(v2_request(evidence)) == await digest(
        v2_request(evidence, upload_url="https://objects.test/other")
    )


@pytest.mark.asyncio
async def test_input_digest_ignores_the_request_time():
    evidence = evidence_for(urls(3))
    assert await digest(v2_request(evidence)) == await digest(
        v2_request(evidence, requested_at="2026-09-27T00:00:00Z")
    )


@pytest.mark.asyncio
async def test_input_digest_ignores_the_evidence_order():
    evidence = evidence_for(urls(3))
    assert await digest(v2_request(evidence)) == await digest(
        v2_request(list(reversed(evidence)))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides", [{"query": "another"}, {"extract_depth": "basic"}]
)
async def test_input_digest_changes_with_the_query_or_depth(overrides):
    evidence = evidence_for(urls(3))
    assert await digest(v2_request(evidence)) != await digest(
        v2_request(evidence, **overrides)
    )


@pytest.mark.asyncio
async def test_input_digest_changes_with_the_evidence():
    assert await digest(v2_request(evidence_for(urls(3)))) != await digest(
        v2_request(evidence_for(urls(2)))
    )


def test_rounds_without_request_time_are_rejected():
    with pytest.raises(ToolFailure) as caught:
        v2_request([], requested_at=None)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.requested_at"


@pytest.mark.parametrize(
    "requested_at",
    [
        "",
        "yesterday",
        "2026-13-01T00:00:00Z",
        "2026-09-26T08:30:00+00:00" + " " * 40,
        5,
        "2026-09-26T08:30:00+03:00",
        "2026-09-26T08:30:00",
        "2026-09-26",
    ],
)
def test_malformed_request_time_is_rejected(requested_at):
    with pytest.raises(ToolFailure) as caught:
        v2_request([], requested_at=requested_at)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.requested_at"
