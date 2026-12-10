from __future__ import annotations

import asyncio
import json
import logging

import httpx

from .artifact_cache import download_bytes
from .errors import ToolFailure
from .http_io import safe_location, upload_bytes, validate_signed_url
from .tavily_transport import tavily_post

logger = logging.getLogger(__name__)
MAX_EXTRACT_RESPONSE_BYTES = 10_485_760


async def extract_from_tavily(
    urls: list[str],
    extract_depth: str,
    client: httpx.AsyncClient,
    *,
    api_key: str,
    base_url: str,
    request_id: str,
    timeout_seconds: float = 120,
) -> dict:
    logger.info(
        "[WEB_EXTRACT] request_id=%s provider=tavily url_count=%d — started",
        request_id,
        len(urls),
    )
    payload = await tavily_post(
        client,
        f"{base_url.rstrip('/')}/extract",
        api_key=api_key,
        json={"urls": urls, "extract_depth": extract_depth},
        max_bytes=MAX_EXTRACT_RESPONSE_BYTES,
        timeout_seconds=timeout_seconds,
        tag="WEB_EXTRACT",
        request_id=request_id,
        provider="Extract provider",
    )
    try:
        decoded = json.loads(payload)
    except (
        RecursionError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
        json.JSONDecodeError,
    ):
        logger.warning(
            "[WEB_EXTRACT] request_id=%s operation=provider code=PROVIDER_RESPONSE_INVALID — provider response was invalid JSON",
            request_id,
        )
        raise ToolFailure(
            "PROVIDER_RESPONSE_INVALID", "Extract provider returned an invalid response"
        ) from None
    if not isinstance(decoded, dict):
        logger.warning(
            "[WEB_EXTRACT] request_id=%s operation=provider code=PROVIDER_RESPONSE_INVALID — provider response was not an object",
            request_id,
        )
        raise ToolFailure(
            "PROVIDER_RESPONSE_INVALID", "Extract provider returned an invalid response"
        )
    return decoded


async def upload_bundle(
    client: httpx.AsyncClient,
    url: str,
    payload: bytes,
    *,
    request_id: str = "-",
) -> None:
    try:
        await upload_bytes(url, payload, content_type="application/json", client=client)
    except ToolFailure as failure:
        logger.warning(
            "[WEB_EXTRACT] request_id=%s operation=upload code=%s — signed object upload failed",
            request_id,
            failure.code,
        )
        raise


async def download_bundle(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int,
    expected_sha256: str,
    timeout_seconds: float = 120,
    request_id: str = "-",
) -> bytes:
    location = safe_location(validate_signed_url(url))
    try:
        async with asyncio.timeout(timeout_seconds):
            return await download_bytes(
                url,
                max_bytes=max_bytes,
                expected_sha256=expected_sha256,
                client=client,
            )
    except TimeoutError:
        failure = ToolFailure(
            "SOURCE_DOWNLOAD_FAILED", f"Could not download source at {location}"
        )
    except ToolFailure as exc:
        failure = exc
    logger.warning(
        "[WEB_EXTRACT] request_id=%s operation=download location=%s code=%s — saved bundle download failed",
        request_id,
        location,
        failure.code,
    )
    raise failure from None
