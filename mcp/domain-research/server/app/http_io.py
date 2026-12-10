from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import Settings, origin_key, scheme_allowed
from .errors import ToolFailure

# Storage drops a transfer of a large artifact (a 40-book index is ~170 MiB)
# mid-way now and then; a fresh connection usually recovers, so a signed PUT or
# GET gets two more attempts on transport errors and 5xx answers before failing.
TRANSFER_ATTEMPTS = 3
TRANSFER_RETRY_DELAYS_SECONDS = (1.0, 5.0)
# A bytes body is one socket write under one write timeout; sent in chunks, the
# timeout fires only when the link stalls.
UPLOAD_CHUNK_BYTES = 256 * 1024

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@dataclass(frozen=True)
class UploadResult:
    sha256: str
    size_bytes: int
    content_type: str


@contextmanager
def temporary_call_directory() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="domain-research-") as directory:
        yield Path(directory)


def safe_location(url: httpx.URL) -> str:
    return f"{url.host or '<invalid-host>'}{url.path or '/'}"


def validate_signed_url(url: str, settings: Settings | None = None) -> httpx.URL:
    if not isinstance(url, str) or not url.strip():
        raise ToolFailure("URL_INVALID", "Signed object URL is invalid")
    if any(character.isspace() or ord(character) < 32 for character in url):
        raise ToolFailure("URL_INVALID", "Signed object URL is invalid")
    try:
        split_url = urlsplit(url)
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, UnicodeError, ValueError):
        raise ToolFailure("URL_INVALID", "Signed object URL is invalid") from None
    if not split_url.hostname or split_url.username or split_url.password:
        raise ToolFailure("URL_INVALID", "Signed object URL is invalid")
    if settings is None:
        settings = Settings.from_env()
    if not scheme_allowed(
        parsed.scheme,
        parsed.host,
        allow_insecure_loopback=settings.allow_insecure_loopback,
        allow_insecure_object_storage=settings.allow_insecure_object_storage,
    ):
        raise ToolFailure(
            "URL_SCHEME_INVALID",
            "Signed object URL must use HTTPS outside local tests",
        )
    origin = origin_key(parsed.scheme, parsed.host, parsed.port)
    if origin not in settings.object_storage_allowed_origins:
        raise ToolFailure(
            "URL_HOST_INVALID",
            "Signed object URL origin is not allowed",
        )
    return parsed


def http_client(settings: Settings | None = None) -> httpx.AsyncClient:
    if settings is None:
        settings = Settings.from_env()
    return httpx.AsyncClient(
        timeout=settings.request_timeout_seconds,
        follow_redirects=False,
    )


def client_context(client: httpx.AsyncClient | None):
    return http_client() if client is None else nullcontext(client)


def identity_encoded(response: httpx.Response) -> bool:
    encoding = response.headers.get("Content-Encoding", "")
    return encoding.strip().casefold() in {"", "identity"}


def is_retryable(exc: httpx.HTTPError) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


def failure_detail(exc: httpx.HTTPError) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


async def _chunks(payload: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(payload), UPLOAD_CHUNK_BYTES):
        yield payload[start : start + UPLOAD_CHUNK_BYTES]


def _valid_content_type(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError:
        return False
    return value == value.strip() and all(32 <= byte < 127 for byte in encoded)


async def upload_bytes(
    url: str,
    payload: bytes,
    *,
    content_type: str,
    client: httpx.AsyncClient | None = None,
) -> UploadResult:
    if not isinstance(payload, bytes):
        raise ToolFailure("INPUT_INVALID", "payload must be bytes")
    if not _valid_content_type(content_type):
        raise ToolFailure(
            "INPUT_INVALID",
            "content_type must be printable ASCII without surrounding whitespace",
        )
    validated_url = validate_signed_url(url)
    location = safe_location(validated_url)

    for attempt in range(1, TRANSFER_ATTEMPTS + 1):
        try:
            async with (
                client_context(client) as http,
                http.stream(
                    "PUT",
                    validated_url,
                    content=_chunks(payload),
                    headers={
                        "Content-Type": content_type,
                        "Content-Length": str(len(payload)),
                    },
                ) as response,
            ):
                response.raise_for_status()
            break
        except httpx.HTTPError as exc:
            detail = failure_detail(exc)
            if attempt < TRANSFER_ATTEMPTS and is_retryable(exc):
                logger.warning(
                    "[SIGNED_IO] operation=upload location=%s attempt=%d/%d cause=%s — retrying",
                    location,
                    attempt,
                    TRANSFER_ATTEMPTS,
                    detail,
                )
                await asyncio.sleep(TRANSFER_RETRY_DELAYS_SECONDS[attempt - 1])
                continue
            logger.warning(
                "[SIGNED_IO] operation=upload location=%s code=UPLOAD_FAILED attempts=%d cause=%s",
                location,
                attempt,
                detail,
            )
            raise ToolFailure(
                "UPLOAD_FAILED",
                f"Could not upload result to {location} ({detail})",
            ) from None

    sha256 = hashlib.sha256(payload).hexdigest()
    logger.info(
        "[SIGNED_IO] operation=upload location=%s bytes=%d sha256=%s",
        location,
        len(payload),
        sha256,
    )
    return UploadResult(
        sha256=sha256,
        size_bytes=len(payload),
        content_type=content_type,
    )
