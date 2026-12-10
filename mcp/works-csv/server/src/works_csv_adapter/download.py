"""Bounded HTTPS/S3 CSV download with SSRF guards and encoding fallback.

HTTPS is one in-process path: `PinnedHttpClient` (or an injected `HttpClient`) connects to the address this module
validated. Planning's isolated worker applies the same `public_address` and URL rules; keep the two copies identical.
"""

import ipaddress
import logging
import os
import socket
import time
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, ConfigDict

from .csv_text import decode_csv_bytes
from .bounded_body import check_declared_length, close_quietly, drain
from .config import (
    WORKS_CSV_ALLOWED_HOSTS,
    WORKS_CSV_ALLOWED_S3_BUCKETS,
    E_DOWNLOAD_FAILED,
    E_ENCODING_UNSUPPORTED,
    E_INTERNAL,
    E_URL_FORBIDDEN,
    E_URL_INVALID,
    FETCH_TIMEOUT_SECONDS,
    MAX_REDIRECTS,
)
from .errors import CsvDomainError, domain_error
from .http_transport import HttpClient, PinnedHttpClient
from .models import DownloadRequest
from .s3_read import S3ReadClient, fetch_s3

__all__ = ("DownloadedCsv", "HttpClient", "S3ReadClient", "download_csv")

# 300, 304 and 305 are not followed: they are not redirects in this service.
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_fail = domain_error
logger = logging.getLogger(__name__)


class DownloadedCsv(BaseModel):
    """Decoded CSV payload with exact encoding label."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    content: str
    encoding: Literal["utf-8-sig", "cp1251"]


def public_address(raw: str) -> bool:
    """True only for a global unicast address; text that is not an IP address is not public.

    IPv4-mapped, 6to4 and NAT64 addresses are judged by the IPv4 address they carry. The deprecated site-local
    range fec0::/10 is refused by name: some Python versions report it as global.
    """
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in ipaddress.ip_network("fec0::/10"):
            return False
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip in ipaddress.ip_network("64:ff9b::/96"):
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return not (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _allowlist(raw: object, *, lower: bool = True) -> frozenset[str]:
    if not isinstance(raw, str):
        return frozenset()
    return frozenset(p.strip().lower() if lower else p.strip() for p in raw.split(",") if p.strip())


def _resolve(hostname: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except Exception as exc:
        logger.warning("[WORKS_CSV][DOWNLOAD] step=dns error_type=%s -- resolution failed", type(exc).__name__)
        raise _fail(E_DOWNLOAD_FAILED, "dns resolution failed", error_type=type(exc).__name__) from None
    out = [str(info[4][0]) for info in infos]
    if not out:
        raise _fail(E_DOWNLOAD_FAILED, "dns resolution failed")
    return out


def _header(headers: object, name: str) -> str | None:
    if not isinstance(headers, Mapping):
        return None
    try:
        want = name.lower()
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == want:
                return None if v is None else str(v)
    except Exception as exc:
        logger.warning("[WORKS_CSV][DOWNLOAD] step=header error_type=%s -- header lookup failed", type(exc).__name__)
        return None
    return None


def _check_https(url: str, allowed: frozenset[str]) -> tuple[str, str]:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise _fail(E_URL_INVALID, "invalid URL") from None
    if (parts.scheme != "https" or not parts.hostname or not parts.path.strip("/")
            or parts.username or parts.password or parts.fragment or port == 0):
        raise _fail(E_URL_INVALID, "HTTPS source refused")
    host = parts.hostname.lower()
    if host not in allowed:
        raise _fail(E_URL_FORBIDDEN, "host not allowlisted")
    try:
        literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    # Each hop is resolved, validated and pinned on its own; no DNS answer is kept between requests.
    addresses = [str(literal)] if literal is not None else _resolve(host)
    for raw in addresses:
        if not public_address(raw):
            raise _fail(E_URL_FORBIDDEN, "forbidden address")
    return host, addresses[0]


def _get(url: str, client: HttpClient, ip: str, hostname: str, deadline: float) -> object:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _fail(E_DOWNLOAD_FAILED, "download timed out")
    parts = urlsplit(url)
    rendered_host = f"[{hostname}]" if ":" in hostname else hostname
    host_header = rendered_host if parts.port in (None, 443) else f"{rendered_host}:{parts.port}"
    try:
        return client.get(
            url,
            timeout=remaining,
            stream=True,
            allow_redirects=False,
            resolved_ip=ip,
            tls_hostname=hostname,
            host_header=host_header,
        )
    except CsvDomainError:
        raise
    except Exception as exc:
        logger.warning("[WORKS_CSV][DOWNLOAD] step=request error_type=%s -- HTTPS request failed", type(exc).__name__)
        raise _fail(E_DOWNLOAD_FAILED, "download failed", error_type=type(exc).__name__) from None


def _redirect_target(current: str, response: object, origin: str, allowed: frozenset[str]) -> str:
    """Next redirect URL; it must stay on https and on the origin or an allowlisted host."""
    location = _header(getattr(response, "headers", {}), "location")
    if not location or not location.strip():
        raise _fail(E_URL_INVALID, "invalid redirect")
    target = urljoin(current, location.strip())
    try:
        parts = urlsplit(target)
    except ValueError:
        raise _fail(E_URL_INVALID, "invalid redirect") from None
    if parts.scheme != "https" or not parts.hostname or not parts.path.strip("/"):
        raise _fail(E_URL_INVALID, "invalid redirect")
    host = parts.hostname.lower()
    if host != origin and host not in allowed:
        raise _fail(E_URL_FORBIDDEN, "host not allowlisted")
    return target


def _fetch_https(url: str, allowed: frozenset[str], client: HttpClient, deadline: float) -> bytes:
    """HTTPS body bytes; every hop is validated, resolved and pinned again before it is followed."""
    try:
        origin = (urlsplit(url).hostname or "").lower()
    except ValueError:
        raise _fail(E_URL_INVALID, "invalid URL") from None
    current = url
    for attempt in range(MAX_REDIRECTS + 1):
        hostname, ip = _check_https(current, allowed)
        response = _get(current, client, ip, hostname, deadline)
        try:
            status = getattr(response, "status_code", None)
            if status in _REDIRECTS:
                if attempt >= MAX_REDIRECTS:
                    raise _fail(E_DOWNLOAD_FAILED, "too many redirects")
                current = _redirect_target(current, response, origin, allowed)
                continue
            if status != 200:
                raise _fail(E_DOWNLOAD_FAILED, "download failed")
            declared = _header(getattr(response, "headers", {}), "content-length")
            if declared is not None:
                check_declared_length(declared)
            return drain(response, deadline, arm=response.arm_read_timeout)
        finally:
            close_quietly(response)
    raise _fail(E_DOWNLOAD_FAILED, "too many redirects")


def _decode(raw: bytes) -> tuple[str, str]:
    try:
        return decode_csv_bytes(raw)
    except UnicodeError as exc:
        logger.warning("[WORKS_CSV][DOWNLOAD] step=decode error_type=%s -- no encoding fits", type(exc).__name__)
        raise _fail(E_ENCODING_UNSUPPORTED, "unsupported encoding") from None


def _internal(exc: BaseException, step: str) -> RuntimeError:
    """Unexpected failure: E_INTERNAL for the caller, the class name for the log."""
    logger.warning("[WORKS_CSV][DOWNLOAD] step=%s error_type=%s -- unexpected failure", step, type(exc).__name__)
    return RuntimeError(E_INTERNAL)


def download_csv(
    request: DownloadRequest,
    *,
    environ: Mapping[str, str] | None = None,
    http_client: HttpClient | None = None,
    s3_client: S3ReadClient | None = None,
    deadline: float | None = None,
) -> DownloadedCsv:
    try:
        deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS if deadline is None else deadline
        if not isinstance(request, DownloadRequest):
            raise _fail(E_URL_INVALID, "invalid URL")
        env: Mapping[str, str] = environ if environ is not None else os.environ
        try:
            scheme = urlsplit(request.csv_url).scheme
        except ValueError:
            raise _fail(E_URL_INVALID, "invalid URL") from None
        if scheme == "https":
            hosts = _allowlist(env.get(WORKS_CSV_ALLOWED_HOSTS) if isinstance(env, Mapping) else None, lower=True)
            if not hosts:
                raise _fail(E_URL_FORBIDDEN, "host not allowlisted")
            client = PinnedHttpClient() if http_client is None else http_client
            raw = _fetch_https(request.csv_url, hosts, client, deadline)
        elif scheme == "s3":
            buckets = _allowlist(env.get(WORKS_CSV_ALLOWED_S3_BUCKETS) if isinstance(env, Mapping) else None, lower=False)
            if not buckets:
                raise _fail(E_URL_FORBIDDEN, "bucket not allowlisted")
            raw = fetch_s3(request.csv_url, buckets, s3_client, deadline)
        else:
            raise _fail(E_URL_INVALID, "unsupported URL scheme")
        if not raw:
            raise _fail(E_DOWNLOAD_FAILED, "download failed")
        text, encoding = _decode(raw)
        try:
            return DownloadedCsv(content=text, encoding=encoding)  # type: ignore[arg-type]
        except Exception as exc:
            raise _internal(exc, "result") from None
    except ValueError as exc:
        if isinstance(exc, CsvDomainError):
            raise
        raise _internal(exc, "download") from None
    except RuntimeError as exc:
        if str(exc) == E_INTERNAL:
            raise
        raise _internal(exc, "download") from None
    except Exception as exc:
        raise _internal(exc, "download") from None
