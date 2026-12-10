import asyncio
import json

import httpx
import pytest
from test_web_snapshot import Transports, evidence_for, snapshot, urls
from test_web_snapshot_determinism import v2_request
from test_web_snapshot_failures import ScriptedTransports, page, pages

from app.errors import ToolFailure

CAP = 1_000_000


def big_pages(chunk):
    return {"results": [page(url, raw_content="x" * 100_000) for url in chunk]}


def codes(result):
    return {item["code"] for item in result.failures}


@pytest.mark.asyncio
async def test_size_cap_reached_at_the_third_chunk_saves_two_and_marks_the_rest():
    transports = ScriptedTransports(
        lambda index, chunk: big_pages(chunk) if index == 2 else pages(chunk)
    )
    result = await snapshot(
        transports, v2_request(evidence_for(urls(80))), max_bundle_bytes=CAP
    )
    assert len(transports.extract_requests) == 3
    assert len(result.source_ids) == 40
    assert codes(result) == {"SOURCE_TOO_LARGE"}
    assert sorted(item["url"] for item in result.failures) == sorted(urls(80)[40:])
    assert len(transports.uploads) == 1 and len(transports.uploads[0]) <= CAP
    assert result.status == "partial"


@pytest.mark.asyncio
async def test_first_chunk_alone_over_the_cap_fails_without_upload():
    transports = ScriptedTransports(lambda index, chunk: big_pages(chunk))
    with pytest.raises(ToolFailure) as caught:
        await snapshot(
            transports, v2_request(evidence_for(urls(25))), max_bundle_bytes=CAP
        )
    assert caught.value.code == "SOURCE_TOO_LARGE"
    assert len(transports.extract_requests) == 1
    assert transports.uploads == []


@pytest.mark.asyncio
async def test_cap_below_an_empty_bundle_is_refused_before_any_extract():
    transports = Transports()
    with pytest.raises(ToolFailure) as caught:
        await snapshot(
            transports, v2_request(evidence_for(urls(3))), max_bundle_bytes=300
        )
    assert caught.value.code == "SOURCE_TOO_LARGE"
    assert transports.extract_requests == [] and transports.uploads == []


async def uncapped_size():
    unlimited = Transports()
    await snapshot(unlimited, v2_request(evidence_for(urls(21))))
    return len(unlimited.uploads[0]), unlimited.uploads


@pytest.mark.asyncio
async def test_bundle_of_exactly_the_cap_is_saved_whole():
    size, uploads = await uncapped_size()
    exact = Transports()
    whole = await snapshot(
        exact, v2_request(evidence_for(urls(21))), max_bundle_bytes=size
    )
    assert exact.uploads == uploads and whole.failures == []


@pytest.mark.asyncio
async def test_cap_one_byte_below_the_whole_bundle_drops_the_last_chunk():
    size, _ = await uncapped_size()
    short = Transports()
    trimmed = await snapshot(
        short, v2_request(evidence_for(urls(21))), max_bundle_bytes=size - 1
    )
    assert len(trimmed.source_ids) == 20
    assert [(item["url"], item["code"]) for item in trimmed.failures] == [
        (urls(21)[20], "SOURCE_TOO_LARGE")
    ]
    assert len(short.uploads[0]) <= size - 1


def hang_on(hanging):
    return lambda index, chunk: (
        asyncio.Event().wait() if index == hanging else pages(chunk)
    )


@pytest.mark.asyncio
async def test_spent_budget_marks_the_remaining_chunks_as_timed_out():
    transports = ScriptedTransports(hang_on(1))
    result = await snapshot(
        transports, v2_request(evidence_for(urls(45))), budget_seconds=0.3
    )
    assert len(transports.extract_requests) == 2
    assert len(result.source_ids) == 20
    assert sorted(item["url"] for item in result.failures) == sorted(urls(45)[20:])
    assert {(item["code"], item["detail"]) for item in result.failures} == {
        ("PROVIDER_TIMEOUT", "snapshot budget exceeded")
    }
    assert len(transports.uploads) == 1


@pytest.mark.asyncio
async def test_budget_spent_before_the_first_chunk_calls_no_extract():
    transports = Transports()
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, v2_request(evidence_for(urls(3))), budget_seconds=0)
    assert caught.value.code == "EXTRACTION_ALL_FAILED"
    assert caught.value.detail == "PROVIDER_TIMEOUT"
    assert transports.extract_requests == [] and transports.uploads == []


class SlowUploadTransports(Transports):
    def __init__(self, delay):
        super().__init__()
        self.delay = delay
        self.objects = httpx.AsyncClient(transport=httpx.MockTransport(self._slow))

    async def _slow(self, http_request):
        await asyncio.sleep(self.delay)
        return self._object(http_request)


@pytest.mark.asyncio
async def test_upload_is_not_cut_short_by_the_extract_budget():
    transports = SlowUploadTransports(delay=0.3)
    result = await snapshot(
        transports, v2_request(evidence_for(urls(2))), budget_seconds=0.1
    )
    assert len(result.source_ids) == 2 and result.failures == []
    assert json.loads(transports.uploads[0])["sources"]
