import httpx
from test_web_snapshot import KEY, Transports, evidence_for, snapshot
from test_web_snapshot_determinism import v2_request
from test_web_snapshot_rounds import discovery_round, rounds_request

from app.discovery_receipts import issue_discovery_receipt

BASE_URL = "https://objects.test/base"
ROUND_TWO = "disc-2"


class BaseTransports(Transports):
    """Serves `base_payload` for every download and answers Extract with text
    that differs from the base, so a copied source is told apart from a
    re-extracted one."""

    def __init__(self, base_payload=b"", download_status=200, **kwargs):
        super().__init__(**kwargs)
        self.base_payload = base_payload
        self.download_status = download_status
        self.downloads = []

    def _extract(self, http_request):
        response = super()._extract(http_request)
        payload = response.json()
        for row in payload.get("results", []):
            row["raw_content"] = f"Fresh body of {row['url']}"
        return httpx.Response(response.status_code, json=payload)

    def _object(self, http_request):
        if http_request.method == "PUT":
            return super()._object(http_request)
        self.downloads.append(str(http_request.url))
        return httpx.Response(self.download_status, content=self.base_payload)


class SavedBase:
    def __init__(self, payload, result):
        self.payload = payload
        self.result = result

    def argument(self, **overrides):
        return {
            "bundle_url": BASE_URL,
            "expected_bundle_sha256": self.result.bundle_sha256,
            "bundle_receipt": self.result.bundle_receipt,
            **overrides,
        }


async def saved_base(evidence, transports=None):
    transports = transports or Transports()
    result = await snapshot(transports, v2_request(evidence))
    return SavedBase(transports.uploads[0], result)


def second_round(evidence, base, **overrides):
    rounds = [discovery_round("disc-1"), discovery_round(ROUND_TWO)]
    return rounds_request(evidence, rounds, base_bundle=base, **overrides)


def round_two_evidence(urls):
    return evidence_for(urls, ROUND_TWO)


def matching(item, query_ids):
    return {
        **item,
        "matched_query_ids": query_ids,
        "discovery_receipt": issue_discovery_receipt(
            item["request_id"], item["source_id"], query_ids, KEY
        ),
    }
