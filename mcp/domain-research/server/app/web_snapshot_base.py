from __future__ import annotations

import logging

import httpx

from .errors import ToolFailure
from .web_snapshot_bundle import MAX_SNAPSHOT_BUNDLE_BYTES
from .web_snapshot_request import MAX_SNAPSHOT_SOURCES, BaseBundle
from .web_sources import load_saved_sources

logger = logging.getLogger(__name__)
BASE_BUNDLE_DESCRIPTION = (
    "Any earlier snapshot bundle, given as that call returned it and verified "
    "by its receipt and sha. Evidence whose source is saved there is copied "
    "unchanged instead of extracted again, so cards and quote receipts made "
    "from it stay valid; copied_source_ids names these sources."
)
_KEPT_FIELDS = ("source_id", "url", "title", "text", "published_date")


def _invalid_base(
    request_id: str, code: str, message: str, detail: str | None = None
) -> ToolFailure:
    logger.warning(
        "[WEB_SNAPSHOT] request_id=%s operation=base_bundle code=%s — base bundle rejected; nothing extracted",
        request_id,
        code,
    )
    return ToolFailure(code, message, path="$.base_bundle", detail=detail)


def _copied(source: dict, evidence: dict, request_id: str) -> dict:
    base_ids = source.get("matched_query_ids", [])
    if not isinstance(base_ids, list) or not all(
        isinstance(item, str) for item in base_ids
    ):
        raise _invalid_base(
            request_id, "SOURCE_BUNDLE_INVALID", "Saved source bundle is invalid"
        )
    return {
        **{key: source.get(key) for key in _KEPT_FIELDS},
        "search_published_date": evidence["published_date"],
        "search_request_id": evidence["request_id"],
        "search_receipt": evidence["search_receipt"],
        "matched_query_ids": sorted({*base_ids, *evidence["matched_query_ids"]}),
    }


async def copy_from_base(
    base: BaseBundle | None,
    evidence: dict[str, dict],
    object_client: httpx.AsyncClient,
    *,
    bundle_receipt_key: str | bytes,
    request_id: str,
    timeout_seconds: float,
) -> tuple[list[dict], dict[str, dict]]:
    """Returns the sources copied from the base bundle and the evidence left
    to extract. A base failure is not a saved source, so its URL is left to
    extract again."""
    if base is None:
        return [], evidence
    try:
        saved = await load_saved_sources(
            object_client,
            base.bundle_url,
            base.expected_bundle_sha256,
            base.bundle_receipt,
            bundle_receipt_key=bundle_receipt_key,
            max_bundle_bytes=MAX_SNAPSHOT_BUNDLE_BYTES,
            request_id=request_id,
            timeout_seconds=timeout_seconds,
            max_sources=MAX_SNAPSHOT_SOURCES,
            tag="WEB_SNAPSHOT",
            operation="base_bundle",
        )
    except ToolFailure as failure:
        raise _invalid_base(
            request_id, failure.code, failure.public_message, failure.detail
        ) from None
    copies = [
        _copied(saved[source_id], item, request_id)
        for source_id, item in evidence.items()
        if source_id in saved
    ]
    rest = {key: item for key, item in evidence.items() if key not in saved}
    logger.info(
        "[WEB_SNAPSHOT] request_id=%s base_sources=%d copied=%d to_extract=%d — base bundle verified",
        request_id,
        len(saved),
        len(copies),
        len(rest),
    )
    return copies, rest
