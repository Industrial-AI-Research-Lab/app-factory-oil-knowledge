from __future__ import annotations

import logging
from uuid import uuid4

import httpx

from .errors import ToolFailure
from .saved_bundle import indexed_sources, load_saved_bundle
from .web_snapshot_bundle import MAX_SNAPSHOT_BUNDLE_BYTES
from .web_snapshot_request import MAX_SNAPSHOT_SOURCES
from .web_source_models import ReadResponse, WebSourceFragment
from .web_source_requests import ReadWebFragmentsRequest

logger = logging.getLogger(__name__)


async def read_web_fragments_impl(
    request: ReadWebFragmentsRequest,
    object_client: httpx.AsyncClient,
    *,
    bundle_receipt_key: str | bytes,
    max_bundle_bytes: int = MAX_SNAPSHOT_BUNDLE_BYTES,
    request_id: str | None = None,
    timeout_seconds: float = 120,
    max_sources: int = MAX_SNAPSHOT_SOURCES,
) -> ReadResponse:
    indexed = await load_saved_sources(
        object_client,
        request.bundle_url,
        request.expected_bundle_sha256,
        request.bundle_receipt,
        bundle_receipt_key=bundle_receipt_key,
        max_bundle_bytes=max_bundle_bytes,
        request_id=request_id,
        timeout_seconds=timeout_seconds,
        max_sources=max_sources,
    )
    fragments = []
    for source_id in request.source_ids:
        source = indexed.get(source_id)
        if source is None:
            logger.warning(
                "[WEB_EXTRACT] request_id=%s operation=read code=INPUT_INVALID — requested source is absent from saved bundle",
                request_id or "-",
            )
            raise ToolFailure(
                "INPUT_INVALID", "source_id does not exist in saved bundle"
            )
        text = source["text"]
        fragment = text[request.start : request.start + request.max_chars_per_source]
        fragments.append(
            WebSourceFragment(
                source_id=source_id,
                url=source.get("url", ""),
                title=source.get("title", ""),
                published_date=source.get("published_date"),
                search_published_date=source.get("search_published_date"),
                search_request_id=source.get("search_request_id"),
                search_receipt=source.get("search_receipt"),
                text=fragment,
                total_chars=len(text),
                truncated=request.start + len(fragment) < len(text),
            )
        )
    identifier = request_id or uuid4().hex
    logger.info(
        "[WEB_EXTRACT] request_id=%s operation=read fragment_count=%d — completed",
        identifier,
        len(fragments),
    )
    return ReadResponse(request_id=identifier, fragments=fragments)


async def load_saved_sources(
    object_client: httpx.AsyncClient,
    bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    *,
    bundle_receipt_key: str | bytes,
    max_bundle_bytes: int,
    request_id: str | None,
    timeout_seconds: float,
    max_sources: int,
    tag: str = "WEB_EXTRACT",
    operation: str = "read",
) -> dict[str, dict]:
    bundle = await load_saved_bundle(
        object_client,
        bundle_url,
        expected_bundle_sha256,
        bundle_receipt,
        bundle_receipt_key=bundle_receipt_key,
        max_bundle_bytes=max_bundle_bytes,
        request_id=request_id,
        timeout_seconds=timeout_seconds,
        max_sources=max_sources,
        tag=tag,
        operation=operation,
    )
    return indexed_sources(bundle)
