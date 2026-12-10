import hashlib
import json

import httpx

from app.snapshot_quotes import SignQuotesRequest, sign_snapshot_quotes_impl
from app.web_source_receipts import issue_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"
URL = "https://source.test/orion"
SOURCE_ID = hashlib.sha256(URL.encode()).hexdigest()
TEXT = (
    "NASA said the [Orion](https://nasa.test/orion) spacecraft passed "
    "its heat-shield test. " + "Padding sentence for long spans. " * 50
)


def bundle_bytes(text=TEXT, extra_sources=()):
    sources = [
        {
            "source_id": SOURCE_ID,
            "url": URL,
            "title": "Orion test",
            "published_date": "2026-09-10",
            "text": text,
        },
        *extra_sources,
    ]
    return json.dumps(
        {
            "schema_version": 1,
            "created_at": "2026-09-17T10:00:00+00:00",
            "query": "orion",
            "sources": sources,
            "failures": [],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def arguments(payload, **changes):
    checksum = hashlib.sha256(payload).hexdigest()
    return {
        "bundle_url": "https://objects.test/bundle",
        "expected_bundle_sha256": checksum,
        "bundle_receipt": issue_bundle_receipt(checksum, KEY),
        "source_id": SOURCE_ID,
        "quotes": [{"start": 14, "end": 90}],
        **changes,
    }


class BundleServer:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    def _handle(self, request):
        self.requests.append(request)
        return httpx.Response(200, content=self.payload)

    async def sign(self, **changes):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle)
        ) as client:
            return await sign_snapshot_quotes_impl(
                SignQuotesRequest(**arguments(self.payload, **changes)),
                client,
                bundle_receipt_key=KEY,
                request_id="req-1",
            )
