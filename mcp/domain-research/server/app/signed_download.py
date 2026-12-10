from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import http_io
from .errors import ToolFailure
from .http_io import (
    client_context,
    failure_detail,
    identity_encoded,
    is_retryable,
    safe_location,
    validate_signed_url,
)

logger = logging.getLogger(__name__)

_SHA256_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
_CONTENT_RANGE_TOTAL = re.compile(r"bytes 0-0/(\d+)")


@dataclass(frozen=True)
class DownloadedObject:
    sha256: str
    size_bytes: int
    etag: str | None


@dataclass(frozen=True)
class ObjectProbe:
    etag: str
    size_bytes: int


def validated_sha256(value: object) -> str:
    if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
        raise ToolFailure("INPUT_INVALID", "expected_sha256 must be 64 hex characters")
    return value.lower()


def validated_max_bytes(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ToolFailure("INPUT_INVALID", "max_bytes must be a positive integer")
    return value


async def download_to_file(
    url: str,
    path: Path,
    *,
    max_bytes: int,
    expected_sha256: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> DownloadedObject:
    validated_max_bytes(max_bytes)
    expected = None if expected_sha256 is None else validated_sha256(expected_sha256)
    validated_url = validate_signed_url(url)
    location = safe_location(validated_url)
    for attempt in range(1, http_io.TRANSFER_ATTEMPTS + 1):
        try:
            downloaded = await _download_once(
                validated_url, path, max_bytes, location, client
            )
            break
        except httpx.HTTPError as exc:
            detail = failure_detail(exc)
            if attempt < http_io.TRANSFER_ATTEMPTS and is_retryable(exc):
                logger.warning(
                    "[SIGNED_IO] operation=download location=%s attempt=%d/%d cause=%s — retrying",
                    location,
                    attempt,
                    http_io.TRANSFER_ATTEMPTS,
                    detail,
                )
                await asyncio.sleep(http_io.TRANSFER_RETRY_DELAYS_SECONDS[attempt - 1])
                continue
            logger.warning(
                "[SIGNED_IO] operation=download location=%s code=SOURCE_DOWNLOAD_FAILED "
                "attempts=%d cause=%s",
                location,
                attempt,
                detail,
            )
            raise ToolFailure(
                "SOURCE_DOWNLOAD_FAILED",
                f"Could not download source at {location} ({detail})",
            ) from None

    if expected is not None and not hmac.compare_digest(downloaded.sha256, expected):
        _warn(location, "SOURCE_CHECKSUM_MISMATCH")
        raise ToolFailure(
            "SOURCE_CHECKSUM_MISMATCH",
            f"Source checksum does not match at {location}",
        )
    logger.info(
        "[SIGNED_IO] operation=download location=%s bytes=%d sha256=%s",
        location,
        downloaded.size_bytes,
        downloaded.sha256,
    )
    return downloaded


async def _download_once(
    url: httpx.URL,
    path: Path,
    max_bytes: int,
    location: str,
    client: httpx.AsyncClient | None,
) -> DownloadedObject:
    digest = hashlib.sha256()
    size = 0
    async with (
        client_context(client) as http,
        http.stream("GET", url) as response,
    ):
        response.raise_for_status()
        if not identity_encoded(response):
            _warn(location, "SOURCE_ENCODING_UNSUPPORTED")
            raise ToolFailure(
                "SOURCE_ENCODING_UNSUPPORTED",
                f"Source encoding is not supported at {location}",
            )
        etag = response.headers.get("ETag")
        # Opened on the loop: a cancellation landing inside a threaded open
        # would leave the handle open while the caller unlinks the file.
        with path.open("wb") as output:
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    _warn(location, "SOURCE_TOO_LARGE")
                    raise ToolFailure(
                        "SOURCE_TOO_LARGE",
                        f"Source at {location} exceeds the download limit",
                    )
                digest.update(chunk)
                await asyncio.to_thread(output.write, chunk)
    return DownloadedObject(sha256=digest.hexdigest(), size_bytes=size, etag=etag)


async def probe_object(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> ObjectProbe | None:
    """The object's ETag and size, read with a one-byte GET through the caller's own URL.

    A presigned URL is signed for GET only, so this is how a caller proves it can
    still read the object; None when storage refuses or does not answer the range.
    """
    validated_url = validate_signed_url(url)
    try:
        async with client_context(client) as http:
            response = await http.get(validated_url, headers={"Range": "bytes=0-0"})
    except httpx.HTTPError:
        return None
    total = _CONTENT_RANGE_TOTAL.fullmatch(response.headers.get("Content-Range", ""))
    etag = response.headers.get("ETag")
    if response.status_code != 206 or total is None or not etag:
        return None
    return ObjectProbe(etag=etag, size_bytes=int(total.group(1)))


def _warn(location: str, code: str) -> None:
    logger.warning("[SIGNED_IO] operation=download location=%s code=%s", location, code)
