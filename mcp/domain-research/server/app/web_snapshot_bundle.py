from __future__ import annotations

import hashlib

from .json_codec import canonical_json_bytes
from .web_snapshot_request import SnapshotRequest

MAX_SNAPSHOT_BUNDLE_BYTES = 20_971_520
STOP_DETAILS = {
    "SOURCE_TOO_LARGE": "snapshot bundle size limit reached",
    "PROVIDER_TIMEOUT": "snapshot budget exceeded",
}


def snapshot_input_digest(request: SnapshotRequest) -> str:
    """Leaves out upload_url and requested_at: they change with every attempt
    while the paid extraction does not."""
    arguments = {
        "search_evidence": sorted(
            request.search_evidence, key=lambda item: item["source_id"]
        ),
        "query": request.query,
        "query_plan_sha256": request.query_plan_sha256,
        "extract_depth": request.extract_depth,
        "discovery_rounds": [item.model_dump() for item in request.rounds],
    }
    if request.base_bundle is not None:
        arguments["base_bundle_sha256"] = request.base_bundle.expected_bundle_sha256
    return hashlib.sha256(
        canonical_json_bytes(
            {"operation": "snapshot_web_sources", "arguments": arguments}
        )
    ).hexdigest()


def snapshot_header(
    request: SnapshotRequest, created_at: str, input_digest: str
) -> dict:
    first_round = request.rounds[0]
    return {
        "schema_version": 1,
        "created_at": created_at,
        "input_digest": input_digest,
        "query": request.query,
        "query_plan_sha256": request.query_plan_sha256,
        "discovery_request_id": first_round.request_id,
        "discovery_stats": first_round.stats,
        "discovery_rounds": [
            item.model_dump(exclude={"stats_receipt"}) for item in request.rounds
        ],
    }


def stop_failure(url: str, code: str) -> dict[str, str]:
    return {"url": url, "code": code, "detail": STOP_DETAILS[code]}


def _joined_bytes(sizes: list[int]) -> int:
    return sum(sizes) + max(len(sizes) - 1, 0)


class SnapshotBundle:
    """Canonical JSON joins list items with commas, so the byte size of the
    final bundle is the empty header plus the item sizes; nothing is encoded
    twice while chunks arrive."""

    def __init__(self, header: dict, max_bytes: int) -> None:
        self._header = {**header, "sources": [], "failures": []}
        self._base = len(canonical_json_bytes(self._header))
        self._max_bytes = max_bytes
        self._source_sizes: list[int] = []
        self._failure_sizes: list[int] = []
        self.sources: list[dict] = []
        self.failures: list[dict[str, str]] = []

    def add(
        self, sources: list[dict], failures: list[dict], pending_urls: list[str]
    ) -> bool:
        """Adds the chunk only if the bundle still fits with every pending URL
        recorded as its widest stop failure, so stopping later never overflows."""
        source_sizes = [len(canonical_json_bytes(item)) for item in sources]
        failure_sizes = [len(canonical_json_bytes(item)) for item in failures]
        reserve = [
            max(
                len(canonical_json_bytes(stop_failure(url, code)))
                for code in STOP_DETAILS
            )
            for url in pending_urls
        ]
        size = (
            self._base
            + _joined_bytes(self._source_sizes + source_sizes)
            + _joined_bytes(self._failure_sizes + failure_sizes + reserve)
        )
        if size > self._max_bytes:
            return False
        self._source_sizes.extend(source_sizes)
        self._failure_sizes.extend(failure_sizes)
        self.sources.extend(sources)
        self.failures.extend(failures)
        return True

    def stop(self, urls: list[str], code: str) -> None:
        for url in urls:
            failure = stop_failure(url, code)
            self._failure_sizes.append(len(canonical_json_bytes(failure)))
            self.failures.append(failure)

    def ordered(self) -> tuple[list[dict], list[dict[str, str]]]:
        return (
            sorted(self.sources, key=lambda item: item["source_id"]),
            sorted(self.failures, key=lambda item: (item["url"], item["code"])),
        )

    def payload(self) -> bytes:
        sources, failures = self.ordered()
        return canonical_json_bytes(
            {**self._header, "sources": sources, "failures": failures}
        )
