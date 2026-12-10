import base64
import hashlib
import hmac
import json

import httpx
import pytest
from app.search_evidence import issue_search_receipt
from app.web_sources import ReadWebFragmentsRequest, read_web_fragments_impl


def test_search_receipt_signs_normalized_date_with_request_and_source():
    url = "https://spe.org/articles/polymer-flooding/"
    signed = {
        "source_id": hashlib.sha256(url.encode()).hexdigest(),
        "url": url,
        "published_date": "2026-03-11",
        "request_id": "search-1",
    }

    receipt = issue_search_receipt(signed, "test-bundle-receipt-key-000000000000")

    payload = json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()
    digest = hmac.new(
        b"test-bundle-receipt-key-000000000000",
        b"AppFactory.web-search-result.v1\x00" + payload,
        hashlib.sha256,
    ).digest()
    assert len(receipt) == 46
    assert receipt == "v1." + base64.urlsafe_b64encode(digest).decode().rstrip("=")


@pytest.mark.asyncio
async def test_read_rejects_forged_search_date_even_with_valid_bundle_receipt():
    from app.errors import ToolFailure
    from app.web_source_receipts import issue_bundle_receipt
    from news_test_support import BUNDLE_RECEIPT_KEY, SOURCE_A
    from test_news_date_provenance import dated_bundle

    bundle = json.loads(dated_bundle())
    bundle["sources"][0]["search_published_date"] = "2026-09-12"
    payload = json.dumps(bundle).encode()
    sha = hashlib.sha256(payload).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=payload)
        )
    ) as objects:
        with pytest.raises(ToolFailure) as error:
            await read_web_fragments_impl(
                ReadWebFragmentsRequest(
                    bundle_url="https://objects.test/bundle",
                    expected_bundle_sha256=sha,
                    bundle_receipt=issue_bundle_receipt(sha, BUNDLE_RECEIPT_KEY),
                    source_ids=[SOURCE_A],
                ),
                objects,
                bundle_receipt_key=BUNDLE_RECEIPT_KEY,
            )
    assert error.value.code == "INPUT_INVALID"
