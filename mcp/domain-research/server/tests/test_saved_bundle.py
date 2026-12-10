import hashlib
import json

import httpx
import pytest
from test_read_web_snapshot import KEY, broad_bundle

from app.errors import ToolFailure
from app.saved_bundle import load_saved_bundle, parse_saved_bundle
from app.web_source_receipts import issue_bundle_receipt


def test_bundle_above_the_source_cap_is_invalid_for_every_reader():
    with pytest.raises(ToolFailure) as caught:
        parse_saved_bundle(broad_bundle(161))

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"
    assert len(parse_saved_bundle(broad_bundle(160))["sources"]) == 160


def test_bundle_without_failures_parses_with_an_empty_list():
    payload = json.dumps({"schema_version": 1, "sources": []}).encode()

    assert parse_saved_bundle(payload)["failures"] == []


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"[]",
        b'{"schema_version": 2, "sources": []}',
        b'{"schema_version": 1, "sources": {}}',
        b'{"schema_version": 1, "sources": [], "failures": {}}',
        '{"schema_version": 1, "sources": ["é"]}'.encode("utf-16"),
    ],
)
def test_malformed_bundle_is_rejected_with_a_stable_code(payload):
    with pytest.raises(ToolFailure) as caught:
        parse_saved_bundle(payload)

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"


@pytest.mark.asyncio
async def test_malformed_checksum_is_rejected_before_any_download():
    requests = []

    def respond(http_request):
        requests.append(http_request)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ToolFailure) as caught:
            await load_saved_bundle(
                client,
                "https://objects.test/bundle",
                "z" * 64,
                "v1." + "A" * 43,
                bundle_receipt_key=KEY,
            )

    assert caught.value.code == "INPUT_INVALID"
    assert requests == []


@pytest.mark.asyncio
async def test_loaded_bundle_keeps_its_sources_and_failures():
    payload = broad_bundle(2)
    checksum = hashlib.sha256(payload).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=payload))
    ) as client:
        bundle = await load_saved_bundle(
            client,
            "https://objects.test/bundle",
            checksum,
            issue_bundle_receipt(checksum, KEY),
            bundle_receipt_key=KEY,
        )

    assert [item["url"] for item in bundle["sources"]] == [
        "https://x.test/0",
        "https://x.test/1",
    ]
    assert bundle["failures"] == []
