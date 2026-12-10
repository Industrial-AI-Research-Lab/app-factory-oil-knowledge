import json

import httpx
import pytest
from test_web_snapshot import KEY, Transports, evidence_for, request, snapshot, urls

from app.discovery_receipts import verify_discovery_receipt
from app.errors import ToolFailure
from app.web_snapshot import verify_snapshot_evidence


@pytest.mark.parametrize(
    "mutate, field",
    [
        (lambda item: item.update(discovery_receipt="v1.bad"), "discovery_receipt"),
        (lambda item: item.update(matched_query_ids=["q02"]), "discovery_receipt"),
        (lambda item: item.update(search_receipt="v1.bad"), "search_receipt"),
        (lambda item: item.update(published_date="2026-09-06"), "search_receipt"),
        (lambda item: item.update(request_id="disc-2"), "search_receipt"),
        (lambda item: item.pop("discovery_receipt"), ""),
        (lambda item: item.update(extra=1), ""),
    ],
)
def test_evidence_error_names_the_item_and_field(mutate, field):
    items = evidence_for(urls(3))
    mutate(items[1])
    with pytest.raises(ToolFailure) as caught:
        verify_snapshot_evidence(request(items), KEY)
    assert caught.value.code == "INPUT_INVALID"
    expected = "search_evidence[1]" + (f".{field}" if field else "")
    assert expected in caught.value.public_message
    assert "search_evidence[0]" not in caught.value.public_message


def test_duplicate_evidence_names_the_repeated_item():
    items = evidence_for(urls(2))
    items.append(dict(items[0]))
    with pytest.raises(ToolFailure) as caught:
        verify_snapshot_evidence(request(items), KEY)
    assert "search_evidence[2].source_id" in caught.value.public_message


def test_request_id_mismatch_names_its_item():
    items = evidence_for(urls(2)) + evidence_for(["https://x.test/9"], "disc-9")
    with pytest.raises(ToolFailure) as caught:
        verify_snapshot_evidence(request(items), KEY)
    assert "search_evidence[2].request_id" in caught.value.public_message


def test_non_object_evidence_item_names_its_index():
    items = evidence_for(urls(1)) + ["text"]
    with pytest.raises(ToolFailure) as caught:
        verify_snapshot_evidence(request(items), KEY)
    assert "search_evidence[1]" in caught.value.public_message


def test_discovery_receipt_error_names_the_given_path():
    item = evidence_for(urls(1))[0]
    item["matched_query_ids"] = []
    with pytest.raises(ToolFailure) as caught:
        verify_discovery_receipt(item, KEY, path="search_evidence[4]")
    assert caught.value.public_message.startswith("search_evidence[4].")


class RateLimitedTransports(Transports):
    def __init__(self):
        super().__init__()
        self.tavily = httpx.AsyncClient(transport=httpx.MockTransport(self._limited))

    def _limited(self, http_request):
        self.extract_requests.append(json.loads(http_request.content)["urls"])
        return httpx.Response(429, json={})


@pytest.mark.asyncio
async def test_provider_rate_limit_stops_the_snapshot_without_upload():
    transports = RateLimitedTransports()
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(evidence_for(urls(25))))
    assert caught.value.code == "PROVIDER_RATE_LIMIT"
    assert len(transports.extract_requests) == 1
    assert transports.uploads == []


class UndatedTransports(Transports):
    def _extract(self, http_request):
        response = super()._extract(http_request)
        payload = json.loads(response.content)
        for row in payload["results"]:
            row["published_date"] = "yesterday"
        return httpx.Response(200, json=payload)


@pytest.mark.asyncio
async def test_snapshot_keeps_pages_whose_extract_date_is_unreadable():
    transports = UndatedTransports()
    result = await snapshot(transports, request(evidence_for(urls(3))))
    assert len(result.source_ids) == 3
    assert result.failures == []


class ScriptedTransports(Transports):
    """Serves Extract call `index` from `script(index, urls)`: a payload dict, an
    httpx.Response, an exception to raise, or an awaitable of one of these."""

    def __init__(self, script):
        super().__init__()
        self.script = script
        self.tavily = httpx.AsyncClient(transport=httpx.MockTransport(self._scripted))

    async def _scripted(self, http_request):
        urls = json.loads(http_request.content)["urls"]
        self.extract_requests.append(urls)
        outcome = self.script(len(self.extract_requests) - 1, urls)
        if hasattr(outcome, "__await__"):
            outcome = await outcome
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, httpx.Response):
            return outcome
        return httpx.Response(200, json=outcome)


def page(url, **fields):
    return {"url": url, "raw_content": f"Body of {url}", "title": "t", **fields}


def pages(urls, **replaced):
    return {"results": [replaced.get(url, page(url)) for url in urls]}


@pytest.mark.asyncio
async def test_redirected_page_fails_alone_and_the_other_nineteen_are_saved():
    moved = "https://x.test/7"
    transports = ScriptedTransports(
        lambda index, chunk: pages(chunk, **{moved: page("https://y.test/moved")})
    )
    result = await snapshot(transports, request(evidence_for(urls(20))))
    assert len(result.source_ids) == 19
    assert [(item["url"], item["code"]) for item in result.failures] == [
        (moved, "PROVIDER_RESPONSE_INVALID")
    ]
    assert result.failures[0]["detail"]
    bundle = json.loads(transports.uploads[0])
    assert moved not in {source["url"] for source in bundle["sources"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("row", "code"),
    [
        ({"raw_content": ""}, "PROVIDER_RESPONSE_INVALID"),
        ({"raw_content": None}, "PROVIDER_RESPONSE_INVALID"),
        ({"title": 7}, "PROVIDER_RESPONSE_INVALID"),
        ({"title": "t" * 2_001}, "PROVIDER_RESPONSE_TOO_LARGE"),
        ({"published_date": "d" * 129}, "PROVIDER_RESPONSE_TOO_LARGE"),
    ],
)
async def test_bad_row_fails_only_its_own_url(row, code):
    bad = "https://x.test/1"
    transports = ScriptedTransports(
        lambda index, chunk: pages(chunk, **{bad: page(bad, **row)})
    )
    result = await snapshot(transports, request(evidence_for(urls(3))))
    assert len(result.source_ids) == 2
    assert [(item["url"], item["code"]) for item in result.failures] == [(bad, code)]


@pytest.mark.asyncio
async def test_page_returned_twice_fails_as_invalid():
    twice = "https://x.test/0"
    transports = ScriptedTransports(
        lambda index, chunk: {"results": [page(url) for url in chunk] + [page(twice)]}
    )
    result = await snapshot(transports, request(evidence_for(urls(3))))
    assert len(result.source_ids) == 2
    assert [(item["url"], item["code"]) for item in result.failures] == [
        (twice, "PROVIDER_RESPONSE_INVALID")
    ]


@pytest.mark.asyncio
async def test_rows_for_urls_nobody_asked_for_are_ignored():
    transports = ScriptedTransports(
        lambda index, chunk: {
            "results": [page(url) for url in chunk] + [page("https://y.test/")]
        }
    )
    result = await snapshot(transports, request(evidence_for(urls(2))))
    assert len(result.source_ids) == 2 and result.failures == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (httpx.Response(500, json={}), "PROVIDER_UNAVAILABLE"),
        (httpx.Response(400, json={}), "PROVIDER_FAILED"),
        (httpx.ReadTimeout("slow"), "PROVIDER_TIMEOUT"),
        (httpx.ConnectError("down"), "PROVIDER_UNAVAILABLE"),
        (httpx.Response(200, content=b"not json"), "PROVIDER_RESPONSE_INVALID"),
        (httpx.Response(200, json={"results": "rows"}), "PROVIDER_RESPONSE_INVALID"),
    ],
)
async def test_failed_chunk_marks_its_urls_with_the_transport_code(outcome, code):
    transports = ScriptedTransports(
        lambda index, chunk: outcome if index == 1 else pages(chunk)
    )
    result = await snapshot(transports, request(evidence_for(urls(25))))
    assert len(result.source_ids) == 20
    assert {item["code"] for item in result.failures} == {code}
    assert sorted(item["url"] for item in result.failures) == sorted(urls(25)[20:])


@pytest.mark.asyncio
async def test_chunk_whose_every_row_is_bad_is_recorded_and_the_next_is_saved():
    transports = ScriptedTransports(
        lambda index, chunk: (
            {"results": [page(url + "/moved") for url in chunk]}
            if index == 0
            else pages(chunk)
        )
    )
    result = await snapshot(transports, request(evidence_for(urls(21))))
    assert len(result.source_ids) == 1
    assert len(result.failures) == 20
    assert {item["code"] for item in result.failures} == {"PROVIDER_RESPONSE_INVALID"}


@pytest.mark.asyncio
async def test_nothing_saved_names_the_most_common_failure_code():
    transports = ScriptedTransports(
        lambda index, chunk: {
            "results": [page(url + "/moved") for url in chunk[1:]],
            "failed_results": [{"url": chunk[0]}],
        }
    )
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, request(evidence_for(urls(3))))
    assert caught.value.code == "EXTRACTION_ALL_FAILED"
    assert caught.value.detail == "PROVIDER_RESPONSE_INVALID"
    assert transports.uploads == []
