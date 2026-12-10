import hashlib
import json

import httpx
import pytest

from app.errors import ToolFailure
from app.tavily_response import canonical_url
from app.web_source_normalization import sources_from_provider
from app.web_source_receipts import issue_bundle_receipt
from app.web_sources import ReadWebFragmentsRequest, read_web_fragments_impl

BUNDLE_RECEIPT_KEY = "test-bundle-receipt-key-000000000000"


def _receipt(payload: bytes) -> str:
    return issue_bundle_receipt(hashlib.sha256(payload).hexdigest(), BUNDLE_RECEIPT_KEY)


class StubTransport:
    def __init__(self, content: bytes) -> None:
        self.client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, content=content)
            )
        )


def _saved_source(**changes: object) -> dict[str, object]:
    url = "https://source.test/a"
    source = {
        "source_id": hashlib.sha256(url.encode()).hexdigest(),
        "url": url,
        "title": "Primary source",
        "published_date": None,
        "text": "evidence",
    }
    source.update(changes)
    return source


def _bundle(source: dict[str, object]) -> bytes:
    return json.dumps({"schema_version": 1, "sources": [source]}).encode()


def test_canonical_url_uses_one_identity_for_homepage():
    assert canonical_url("https://source.test") == "https://source.test/"
    assert canonical_url("https://source.test/") == "https://source.test/"


def test_provider_homepage_spelling_reconciles_with_requested_url():
    sources, failures = sources_from_provider(
        {
            "results": [
                {
                    "url": "https://source.test/",
                    "raw_content": "evidence",
                }
            ],
            "failed_results": [],
        },
        {canonical_url("https://source.test")},
    )

    assert failures == []
    assert sources[0]["url"] == "https://source.test/"
    assert (
        sources[0]["source_id"] == hashlib.sha256(b"https://source.test/").hexdigest()
    )


REDIRECTED = {
    "results": [
        {"url": "https://source.test/a", "raw_content": "evidence"},
        {"url": "https://elsewhere.test/b", "raw_content": "moved"},
    ]
}


def test_normalizer_fails_only_the_redirected_url():
    sources, failures = sources_from_provider(
        REDIRECTED, {"https://source.test/a", "https://source.test/b"}
    )
    assert [source["url"] for source in sources] == ["https://source.test/a"]
    assert [(item["url"], item["code"]) for item in failures] == [
        ("https://source.test/b", "PROVIDER_RESPONSE_INVALID")
    ]


def test_normalizer_with_every_page_failed_raises_nothing():
    sources, failures = sources_from_provider(
        {"results": [], "failed_results": [{"url": "https://source.test/a"}]},
        {"https://source.test/a"},
    )
    assert sources == []
    assert failures == [{"url": "https://source.test/a", "code": "PROVIDER_FAILED"}]


@pytest.mark.asyncio
async def test_read_rejects_malformed_saved_url_as_source_bundle_invalid():
    bundle = _bundle(_saved_source(url="http://["))
    objects = StubTransport(bundle)

    async with objects.client:
        with pytest.raises(ToolFailure) as caught:
            await read_web_fragments_impl(
                ReadWebFragmentsRequest(
                    bundle_url="https://objects.test/get",
                    expected_bundle_sha256=hashlib.sha256(bundle).hexdigest(),
                    bundle_receipt=_receipt(bundle),
                    source_ids=[hashlib.sha256(b"https://source.test/a").hexdigest()],
                ),
                objects.client,
                bundle_receipt_key=BUNDLE_RECEIPT_KEY,
            )

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"


@pytest.mark.asyncio
async def test_read_rejects_non_iso_saved_publication_date():
    source = _saved_source(published_date="2026/09/17")
    bundle = _bundle(source)
    objects = StubTransport(bundle)

    async with objects.client:
        with pytest.raises(ToolFailure) as caught:
            await read_web_fragments_impl(
                ReadWebFragmentsRequest(
                    bundle_url="https://objects.test/get",
                    expected_bundle_sha256=hashlib.sha256(bundle).hexdigest(),
                    bundle_receipt=_receipt(bundle),
                    source_ids=[source["source_id"]],
                ),
                objects.client,
                bundle_receipt_key=BUNDLE_RECEIPT_KEY,
            )

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"


@pytest.mark.asyncio
async def test_read_rejects_saved_source_id_not_matching_canonical_url():
    source = _saved_source(source_id="b" * 64)
    bundle = _bundle(source)
    objects = StubTransport(bundle)

    async with objects.client:
        with pytest.raises(ToolFailure) as caught:
            await read_web_fragments_impl(
                ReadWebFragmentsRequest(
                    bundle_url="https://objects.test/get",
                    expected_bundle_sha256=hashlib.sha256(bundle).hexdigest(),
                    bundle_receipt=_receipt(bundle),
                    source_ids=[source["source_id"]],
                ),
                objects.client,
                bundle_receipt_key=BUNDLE_RECEIPT_KEY,
            )

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"
