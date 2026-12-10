"""One reader for the bundle snapshot_web_sources saves, so every tool that
opens it applies the same receipt, checksum, shape and evidence rules."""

from __future__ import annotations

import json
import logging

import httpx

from .errors import ToolFailure
from .search_evidence import saved_search_evidence, verify_search_evidence
from .web_snapshot_bundle import MAX_SNAPSHOT_BUNDLE_BYTES
from .web_snapshot_request import MAX_SNAPSHOT_SOURCES
from .web_source_normalization import valid_saved_failure, valid_saved_source
from .web_source_receipts import (
    valid_bundle_receipt,
    valid_bundle_sha256,
    verify_bundle_receipt,
)
from .web_source_transport import download_bundle

logger = logging.getLogger(__name__)


def parse_saved_bundle(
    payload: bytes, *, max_sources: int = MAX_SNAPSHOT_SOURCES
) -> dict:
    try:
        bundle = json.loads(payload)
        sources = bundle["sources"]
        failures = bundle.get("failures", [])
        if (
            bundle["schema_version"] != 1
            or not isinstance(sources, list)
            or not isinstance(failures, list)
        ):
            raise ValueError
        indexed = {source["source_id"]: source for source in sources}
        if (
            len(sources) > max_sources
            or len(indexed) != len(sources)
            or any(not valid_saved_source(source) for source in sources)
            or any(not valid_saved_failure(failure) for failure in failures)
        ):
            raise ValueError
    except (
        KeyError,
        RecursionError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ):
        raise ToolFailure(
            "SOURCE_BUNDLE_INVALID", "Saved source bundle is invalid"
        ) from None
    bundle["failures"] = failures
    return bundle


async def load_saved_bundle(
    object_client: httpx.AsyncClient,
    bundle_url: str,
    expected_bundle_sha256: str,
    bundle_receipt: str,
    *,
    bundle_receipt_key: str | bytes,
    max_bundle_bytes: int = MAX_SNAPSHOT_BUNDLE_BYTES,
    request_id: str | None = None,
    timeout_seconds: float = 120,
    max_sources: int = MAX_SNAPSHOT_SOURCES,
    tag: str = "WEB_EXTRACT",
    operation: str = "read",
) -> dict:
    if not valid_bundle_sha256(expected_bundle_sha256) or not valid_bundle_receipt(
        bundle_receipt
    ):
        raise ToolFailure("INPUT_INVALID", "Bundle checksum or receipt is invalid")
    verify_bundle_receipt(expected_bundle_sha256, bundle_receipt, bundle_receipt_key)
    payload = await download_bundle(
        object_client,
        bundle_url,
        max_bytes=max_bundle_bytes,
        expected_sha256=expected_bundle_sha256,
        timeout_seconds=timeout_seconds,
        request_id=request_id or "-",
    )
    try:
        bundle = parse_saved_bundle(payload, max_sources=max_sources)
    except ToolFailure:
        logger.warning(
            "[%s] request_id=%s operation=%s code=SOURCE_BUNDLE_INVALID — saved bundle failed validation",
            tag,
            request_id or "-",
            operation,
        )
        raise
    for source in bundle["sources"]:
        evidence = saved_search_evidence(source)
        if evidence is not None:
            try:
                verify_search_evidence(evidence, bundle_receipt_key)
            except ToolFailure:
                logger.warning(
                    "[%s] request_id=%s operation=%s — search evidence rejected",
                    tag,
                    request_id or "-",
                    operation,
                )
                raise
    return bundle


def indexed_sources(bundle: dict) -> dict[str, dict]:
    return {source["source_id"]: source for source in bundle["sources"]}
