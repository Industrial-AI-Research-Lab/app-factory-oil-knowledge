from __future__ import annotations

import asyncio
import hashlib
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

import httpx

from .errors import ToolFailure
from .web_snapshot_base import copy_from_base
from .web_snapshot_bundle import (
    MAX_SNAPSHOT_BUNDLE_BYTES,
    SnapshotBundle,
    snapshot_header,
    snapshot_input_digest,
)
from .web_snapshot_request import (
    MAX_SNAPSHOT_SOURCES,
    SnapshotRequest,
    verify_snapshot_evidence,
)
from .web_source_models import ExtractResponse
from .web_source_normalization import EXTRACT_FAILURE_CODES, sources_from_provider
from .web_source_receipts import issue_bundle_receipt
from .web_source_transport import extract_from_tavily, upload_bundle

__all__ = [
    "MAX_SNAPSHOT_BUNDLE_BYTES",
    "MAX_SNAPSHOT_SOURCES",
    "SnapshotRequest",
    "SnapshotResponse",
    "snapshot_web_sources_impl",
    "verify_snapshot_evidence",
]

logger = logging.getLogger(__name__)
EXTRACT_CHUNK = 20
MAX_PREVIEW_CHARS = 600
DEFAULT_SNAPSHOT_BUDGET_SECONDS = 480.0
# Retrying the next chunk against a revoked key or an exhausted quota only
# repeats the same refusal, so these stop the snapshot instead of marking URLs.
_SNAPSHOT_STOPPERS = frozenset({"PROVIDER_AUTH", "PROVIDER_RATE_LIMIT"})


class SnapshotResponse(ExtractResponse):
    query_plan_sha256: str
    discovery_request_id: str
    discovery_rounds: list[dict]
    input_digest: str
    created_at: str
    copied_source_ids: list[str]


@dataclass(frozen=True)
class _Extractor:
    request: SnapshotRequest
    client: httpx.AsyncClient
    api_key: str
    base_url: str
    request_id: str
    timeout_seconds: float

    async def chunk(
        self, index: int, urls: list[str]
    ) -> tuple[list[dict], list[dict[str, str]]]:
        chunk_id = f"{self.request_id}.{index}"
        try:
            provider = await extract_from_tavily(
                urls,
                self.request.extract_depth,
                self.client,
                api_key=self.api_key,
                base_url=self.base_url,
                request_id=chunk_id,
                timeout_seconds=self.timeout_seconds,
            )
            sources, failures = sources_from_provider(
                provider, set(urls), request_id=chunk_id
            )
        except ToolFailure as failure:
            if failure.code in _SNAPSHOT_STOPPERS:
                raise
            code = (
                failure.code
                if failure.code in EXTRACT_FAILURE_CODES
                else "PROVIDER_FAILED"
            )
            logger.warning(
                "[WEB_SNAPSHOT] request_id=%s chunk_urls=%d code=%s — chunk failed, its URLs are recorded as failures",
                chunk_id,
                len(urls),
                code,
            )
            return [], [
                {"url": url, "code": code, "detail": failure.public_message}
                for url in urls
            ]
        if failures:
            logger.warning(
                "[WEB_SNAPSHOT] request_id=%s chunk_urls=%d failed_urls=%d codes=%s — some pages failed and are recorded as failures",
                chunk_id,
                len(urls),
                len(failures),
                ",".join(sorted({item["code"] for item in failures})),
            )
        return sources, failures


def _stop(bundle: SnapshotBundle, urls: list[str], code: str, request_id: str) -> str:
    logger.warning(
        "[WEB_SNAPSHOT] request_id=%s code=%s remaining_urls=%d — extraction stopped early; the remaining URLs are recorded as failures and the partial bundle is saved",
        request_id,
        code,
        len(urls),
    )
    bundle.stop(urls, code)
    return code


async def _extract_into(
    bundle: SnapshotBundle,
    evidence: dict[str, dict],
    extractor: _Extractor,
    budget_seconds: float,
) -> str | None:
    """Returns the code that stopped extraction early, or None."""
    urls = [item["url"] for item in evidence.values()]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_seconds
    for start in range(0, len(urls), EXTRACT_CHUNK):
        rest = urls[start:]
        if loop.time() >= deadline:
            return _stop(bundle, rest, "PROVIDER_TIMEOUT", extractor.request_id)
        try:
            async with asyncio.timeout_at(deadline):
                sources, failures = await extractor.chunk(
                    start // EXTRACT_CHUNK, rest[:EXTRACT_CHUNK]
                )
        except TimeoutError:
            return _stop(bundle, rest, "PROVIDER_TIMEOUT", extractor.request_id)
        for source in sources:
            item = evidence[source["source_id"]]
            source.update(
                search_published_date=item["published_date"],
                search_request_id=item["request_id"],
                search_receipt=item["search_receipt"],
                matched_query_ids=item["matched_query_ids"],
            )
        if not bundle.add(sources, failures, rest[EXTRACT_CHUNK:]):
            return _stop(bundle, rest, "SOURCE_TOO_LARGE", extractor.request_id)
    return None


def _nothing_saved(
    request_id: str, failures: list[dict], stopped: str | None
) -> ToolFailure:
    if stopped == "SOURCE_TOO_LARGE":
        logger.warning(
            "[WEB_SNAPSHOT] request_id=%s code=SOURCE_TOO_LARGE — the first extracted pages alone exceed the size limit; nothing uploaded",
            request_id,
        )
        return ToolFailure(
            "SOURCE_TOO_LARGE", "Saved source bundle exceeds the size limit"
        )
    counts = Counter(item["code"] for item in failures)
    common = min(counts, key=lambda code: (-counts[code], code))
    logger.warning(
        "[WEB_SNAPSHOT] request_id=%s url_count=%d codes=%s code=EXTRACTION_ALL_FAILED — no page was extracted; nothing uploaded",
        request_id,
        len(failures),
        dict(sorted(counts.items())),
    )
    return ToolFailure(
        "EXTRACTION_ALL_FAILED",
        "Extract provider returned no usable pages",
        detail=common,
    )


async def snapshot_web_sources_impl(
    request: SnapshotRequest,
    tavily_client: httpx.AsyncClient,
    object_client: httpx.AsyncClient,
    *,
    api_key: str,
    bundle_receipt_key: str | bytes,
    base_url: str,
    clock: Callable[[], datetime] = datetime.now,
    request_id: str | None = None,
    max_bundle_bytes: int = MAX_SNAPSHOT_BUNDLE_BYTES,
    timeout_seconds: float = 120,
    budget_seconds: float = DEFAULT_SNAPSHOT_BUDGET_SECONDS,
) -> SnapshotResponse:
    identifier = request_id or uuid4().hex
    evidence = verify_snapshot_evidence(request, bundle_receipt_key)
    copies, pending = await copy_from_base(
        request.base_bundle,
        evidence,
        object_client,
        bundle_receipt_key=bundle_receipt_key,
        request_id=identifier,
        timeout_seconds=timeout_seconds,
    )
    urls = [item["url"] for item in pending.values()]
    created_at = (
        request.requested_at_utc
        if request.requested_at_utc is not None
        else clock().isoformat()
    )
    input_digest = snapshot_input_digest(request)
    bundle = SnapshotBundle(
        snapshot_header(request, created_at, input_digest), max_bundle_bytes
    )
    if not bundle.add(copies, [], urls):
        logger.warning(
            "[WEB_SNAPSHOT] request_id=%s max_bytes=%d copied=%d code=SOURCE_TOO_LARGE — the copied sources plus the stop-failure reserve for the URLs to extract exceed the size limit; nothing extracted",
            identifier,
            max_bundle_bytes,
            len(copies),
        )
        raise ToolFailure(
            "SOURCE_TOO_LARGE", "Saved source bundle exceeds the size limit"
        )
    extractor = _Extractor(
        request, tavily_client, api_key, base_url, identifier, timeout_seconds
    )
    stopped = await _extract_into(bundle, pending, extractor, budget_seconds)
    if urls and not bundle.sources:
        raise _nothing_saved(identifier, bundle.failures, stopped)
    if not evidence:
        logger.warning(
            "[WEB_SNAPSHOT] request_id=%s — no evidence; saving an empty snapshot",
            identifier,
        )
    payload = bundle.payload()
    await upload_bundle(
        object_client, request.upload_url, payload, request_id=identifier
    )
    bundle_sha256 = hashlib.sha256(payload).hexdigest()
    sources, failures = bundle.ordered()
    logger.info(
        "[WEB_SNAPSHOT] request_id=%s rounds=%d source_count=%d failure_count=%d stopped=%s bytes=%d sha256=%s input_digest=%s — completed",
        identifier,
        len(request.rounds),
        len(sources),
        len(failures),
        stopped,
        len(payload),
        bundle_sha256,
        input_digest,
    )
    return SnapshotResponse(
        status="partial" if failures else "ok",
        request_id=identifier,
        bundle_sha256=bundle_sha256,
        bundle_receipt=issue_bundle_receipt(bundle_sha256, bundle_receipt_key),
        size_bytes=len(payload),
        source_ids=[source["source_id"] for source in sources],
        previews=[
            {
                "source_id": source["source_id"],
                "text": source["text"][:MAX_PREVIEW_CHARS],
                "truncated": len(source["text"]) > MAX_PREVIEW_CHARS,
            }
            for source in sources
        ],
        failures=failures,
        query_plan_sha256=request.query_plan_sha256,
        discovery_request_id=request.rounds[0].request_id,
        discovery_rounds=[item.model_dump() for item in request.rounds],
        input_digest=input_digest,
        created_at=created_at,
        copied_source_ids=sorted(source["source_id"] for source in copies),
    )
