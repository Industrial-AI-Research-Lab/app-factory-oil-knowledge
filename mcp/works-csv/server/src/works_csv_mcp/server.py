"""FastMCP transport wrapper for the works-csv MCP.

CSV parsing, bounded download, normalization, and storage live behind the
public works_csv_adapter API.
"""

import argparse
import asyncio
import logging
import os
import threading
import time
from urllib.parse import urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from works_csv_adapter import (
    ADMISSION_TIMEOUT_SECONDS,
    CsvRow,
    Dialect,
    DownloadRequest,
    E_DOWNLOAD_FAILED,
    E_INTERNAL,
    E_URL_INVALID,
    NormalizeDelimiter,
    NormalizeResult,
    UploadResult,
    WORKS_TABLE_SCHEMA,
    WriteResult,
    works_csv_download_normalize_upload as _works_csv_download_normalize_upload,
    works_csv_normalize_inline as _works_csv_normalize_inline,
    works_csv_write_normalized as _works_csv_write_normalized,
)
from works_csv_adapter.config import FETCH_TIMEOUT_SECONDS, MAX_CONTENT_CHARS, MAX_DOWNLOAD_BYTES, MAX_ROWS
from works_csv_adapter.runtime_limits import max_concurrent
from mcp_transport import stateless_http_enabled
from mcp_transport.isolated_process import CLEANUP_SECONDS

logger = logging.getLogger(__name__)

__all__ = (
    "mcp",
    "main",
    "works_csv_normalize_inline",
    "works_csv_write_normalized",
    "works_csv_download_normalize_upload",
)

HOST = "0.0.0.0"
try:
    PORT = int(os.environ.get("PORT", "8080"))
except ValueError:
    PORT = 8080
if not 1 <= PORT <= 65535:
    PORT = 8080
MCP_PATH = "/mcp"

_MCP_ALLOWED_HOSTS_ENV = "MCP_ALLOWED_HOSTS"
_MCP_ALLOWED_ORIGINS_ENV = "MCP_ALLOWED_ORIGINS"

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _published_port() -> int | None:
    """Host port the container is published on (MCP_PUBLISHED_PORT), if any: host clients send it in Host."""
    raw = os.environ.get("MCP_PUBLISHED_PORT", "").strip()
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else None


_DEFAULT_PORTS = tuple(dict.fromkeys(port for port in (PORT, _published_port()) if port))
_DEFAULT_ALLOWED_HOSTS = tuple(
    dict.fromkeys(
        [f"{host}:{port}" for port in _DEFAULT_PORTS for host in _LOOPBACK_HOSTS]
        + (list(_LOOPBACK_HOSTS) if PORT in (80, 443) else [])
    )
)
_DEFAULT_ALLOWED_ORIGINS = tuple(
    f"{scheme}://{host}" for scheme in ("http", "https") for host in _DEFAULT_ALLOWED_HOSTS
)


def _normalize_host(value: str) -> str:
    """Validate and canonicalize one exact Host authority; wildcards are forbidden."""
    if not value or value != value.strip() or "*" in value:
        raise ValueError("MCP allow-list entries must be exact hosts")
    try:
        parts = urlsplit(f"//{value}")
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError("invalid MCP Host allow-list entry") from None
    if not hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment:
        raise ValueError("invalid MCP Host allow-list entry")
    normalized = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
    if port is not None:
        normalized += f":{port}"
    if normalized != value.lower():
        raise ValueError("MCP Host allow-list entries must use canonical host:port syntax")
    return normalized


def _normalize_origin(value: str) -> str:
    """Validate one exact HTTP(S) origin without path, credentials, or wildcard."""
    if not value or value != value.strip() or "*" in value:
        raise ValueError("MCP allow-list entries must be exact origins")
    try:
        parts = urlsplit(value)
        scheme = parts.scheme.lower()
        authority = _normalize_host(parts.netloc)
    except ValueError:
        raise ValueError("invalid MCP Origin allow-list entry") from None
    if scheme not in {"http", "https"} or not parts.netloc or parts.path or parts.query or parts.fragment:
        raise ValueError("invalid MCP Origin allow-list entry")
    normalized = f"{scheme}://{authority}"
    if normalized != value.lower():
        raise ValueError("MCP Origin allow-list entries must use canonical origin syntax")
    return normalized


def _allow_list(
    raw: str | None,
    default: tuple[str, ...],
    *,
    normalize,
) -> list[str]:
    if raw is None or not raw.strip():
        return [*default]
    entries = [part.strip() for part in raw.split(",")]
    if any(not part for part in entries):
        raise ValueError("MCP allow-list contains an empty entry")
    normalized = [normalize(part) for part in entries]
    return [*dict.fromkeys(normalized)]


def build_transport_security() -> TransportSecuritySettings:
    """Explicit loopback-only DNS rebinding protection (host is 0.0.0.0)."""
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allow_list(
            os.environ.get(_MCP_ALLOWED_HOSTS_ENV), _DEFAULT_ALLOWED_HOSTS, normalize=_normalize_host
        ),
        allowed_origins=_allow_list(
            os.environ.get(_MCP_ALLOWED_ORIGINS_ENV), _DEFAULT_ALLOWED_ORIGINS, normalize=_normalize_origin
        ),
    )


mcp = FastMCP(
    "works-csv",
    host=HOST,
    port=PORT,
    stateless_http=stateless_http_enabled(),
    transport_security=build_transport_security(),
)
_DOWNLOAD_SLOT_COUNT = max_concurrent()
_DOWNLOAD_SLOTS = threading.BoundedSemaphore(_DOWNLOAD_SLOT_COUNT)


@mcp.tool(
    name="works_csv_normalize_inline",
    description=f"Normalize CSV text holding {WORKS_TABLE_SCHEMA} into structured rows, without serializing. "
    f"Inline input is limited to {MAX_CONTENT_CHARS} characters.",
)
def works_csv_normalize_inline(content: str, delimiter: NormalizeDelimiter = "auto") -> NormalizeResult:
    try:
        return _works_csv_normalize_inline(content, delimiter)
    except ValueError:
        raise
    except Exception:
        raise RuntimeError(E_INTERNAL) from None


@mcp.tool(
    name="works_csv_write_normalized",
    description=f"Serialize normalized rows of {WORKS_TABLE_SCHEMA} to machine CSV with unchanged IDs and dependencies. "
    "spreadsheet_safe=true produces a display-only export with formula guards; never pass that export to Planning. "
    f"Inline output is limited to {MAX_CONTENT_CHARS} characters.",
)
def works_csv_write_normalized(
    rows: list[CsvRow], delimiter: Dialect = ";", spreadsheet_safe: bool = False
) -> WriteResult:
    try:
        return _works_csv_write_normalized(rows, delimiter, spreadsheet_safe=spreadsheet_safe)
    except ValueError:
        raise
    except Exception:
        raise RuntimeError(E_INTERNAL) from None


def _download_in_slot(request, deadline=None):
    """Wait up to ADMISSION_TIMEOUT_SECONDS for a configured request slot.

    A worker that cannot acquire a download slot within the admission timeout returns a busy error.
    The download/normalize/upload budget includes this wait.
    """
    deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS if deadline is None else deadline
    wait = max(0.0, min(ADMISSION_TIMEOUT_SECONDS, deadline - time.monotonic()))
    if not _DOWNLOAD_SLOTS.acquire(timeout=wait):
        logger.warning("[WORKS_CSV][ADMISSION] reason=%s slots=%d -- no download slot in time", "busy", _DOWNLOAD_SLOT_COUNT)
        raise ValueError(f"{E_DOWNLOAD_FAILED}: busy")
    try:
        return _works_csv_download_normalize_upload(request, deadline=deadline)
    finally:
        _DOWNLOAD_SLOTS.release()


@mcp.tool(
    name="works_csv_download_normalize_upload",
    description=f"Download one CSV holding {WORKS_TABLE_SCHEMA}, normalize it, serialize it and upload the result to S3. "
    f"Input and normalized output are each limited to {MAX_DOWNLOAD_BYTES} bytes and {MAX_ROWS} data rows; "
    "the inline character limit does not apply.",
)
async def works_csv_download_normalize_upload(csv_url: str) -> UploadResult:
    try:
        request = DownloadRequest(csv_url=csv_url)
    except Exception:
        raise ValueError(f"{E_URL_INVALID}: invalid URL") from None
    try:
        # Network I/O runs off the event loop: a slow source or store delays only this call.
        deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS
        return await asyncio.wait_for(
            asyncio.to_thread(_download_in_slot, request, deadline),
            timeout=FETCH_TIMEOUT_SECONDS + CLEANUP_SECONDS + 0.1,
        )
    except asyncio.TimeoutError:
        logger.warning("[WORKS_CSV][ADMISSION] reason=deadline -- worker queue or cleanup exceeded the budget")
        raise ValueError(f"{E_DOWNLOAD_FAILED}: operation deadline exceeded") from None
    except ValueError:
        raise
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError(E_INTERNAL) from None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="works_csv_mcp")
    parser.add_argument(
        "--transport",
        default="streamable-http",
        choices=("streamable-http",),
        help="MCP transport (AppFactory mode: streamable-http)",
    )
    parser.parse_args(argv)
    logger.info("[WORKS_CSV][ADMISSION] max_concurrent=%d -- configured pipeline capacity", _DOWNLOAD_SLOT_COUNT)
    logger.info(
        "[WORKS_CSV][SERVE] host=%s port=%d path=%s -- starting",
        HOST,
        PORT,
        MCP_PATH,
    )
    mcp.run(transport="streamable-http")
