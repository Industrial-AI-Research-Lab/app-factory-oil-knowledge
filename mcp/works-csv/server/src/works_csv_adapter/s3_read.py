"""Fetch one S3 object: a supervised SDK process by default, or an injected client."""

import logging
from collections.abc import Callable, Mapping
from typing import Protocol
from urllib.parse import urlsplit

from .bounded_body import check_declared_length, close_quietly, drain, remaining
from .config import E_DOWNLOAD_FAILED, E_LIMIT_DOWNLOAD, E_URL_FORBIDDEN, E_URL_INVALID, MAX_DOWNLOAD_BYTES
from .errors import CsvDomainError, domain_error
from .s3_transfer import S3TransferTooLarge, download_s3

__all__ = ("S3ReadClient", "fetch_s3", "split_s3")

logger = logging.getLogger(__name__)


class S3ReadClient(Protocol):
    """Injected in-process client; its calls and response bodies must honor the remaining budget.

    The default SDK transport runs in a supervised process instead.
    """

    def head_object(self, *, Bucket: str, Key: str) -> object: ...
    def get_object(self, *, Bucket: str, Key: str) -> object: ...


def split_s3(url: str) -> tuple[str, str]:
    """Bucket and key of an s3:// URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise domain_error(E_URL_INVALID, "invalid URL") from None
    if parts.scheme != "s3":
        raise domain_error(E_URL_INVALID, "unsupported URL scheme")
    if parts.username or parts.password or parts.fragment:
        raise domain_error(E_URL_INVALID, "URL must include bucket and key")
    bucket, key = parts.netloc, parts.path.lstrip("/")
    if not bucket or not key or not key.strip("/"):
        raise domain_error(E_URL_INVALID, "URL must include bucket and key")
    return bucket, key


def _call(function: Callable, **arguments: str) -> object:
    """Call an injected client method; its own failure becomes the safe error, a domain error passes."""
    try:
        return function(**arguments)
    except CsvDomainError:
        raise
    except Exception as exc:
        logger.warning("[WORKS_CSV][S3_READ] op=%s error_type=%s -- injected client call failed", function.__name__, type(exc).__name__)
        from .errors import exception_kind

        error = domain_error(E_DOWNLOAD_FAILED, "download failed", error_type=exception_kind(exc))
        error.step = "download"
        raise error from None


def _download_in_process(client: object, bucket: str, key: str, deadline: float) -> bytes:
    head_fn = getattr(client, "head_object", None)
    if callable(head_fn):
        remaining(deadline)
        head = _call(head_fn, Bucket=bucket, Key=key)
        remaining(deadline)
        if isinstance(head, Mapping):
            declared = head.get("ContentLength", head.get("Content-Length"))
            if declared is not None:
                check_declared_length(declared)
    get_fn = getattr(client, "get_object", None)
    if not callable(get_fn):
        raise domain_error(E_DOWNLOAD_FAILED, "download failed")
    remaining(deadline)
    obj = _call(get_fn, Bucket=bucket, Key=key)
    body = (
        obj.get("Body", obj.get("body"))
        if isinstance(obj, Mapping)
        else (getattr(obj, "Body", None) or getattr(obj, "body", None))
    )
    if body is None:
        logger.warning("[WORKS_CSV][S3_READ] reason=no_body -- object response has no body")
        raise domain_error(E_DOWNLOAD_FAILED, "download failed")
    try:
        remaining(deadline)
        return drain(body, deadline)
    finally:
        close_quietly(body)


def fetch_s3(url: str, allowed: frozenset[str], s3: S3ReadClient | None, deadline: float) -> bytes:
    """The object's bytes. Without an injected client the SDK runs in a supervised process under `deadline`."""
    bucket, key = split_s3(url)
    if bucket not in allowed:
        raise domain_error(E_URL_FORBIDDEN, "bucket not allowlisted")
    if s3 is not None:
        return _download_in_process(s3, bucket, key, deadline)
    try:
        return download_s3(bucket, key, deadline, MAX_DOWNLOAD_BYTES)
    except S3TransferTooLarge:
        raise domain_error(E_LIMIT_DOWNLOAD, "download too large") from None
    except TimeoutError:
        raise domain_error(E_DOWNLOAD_FAILED, "download timed out") from None
    except Exception as exc:
        logger.warning("[WORKS_CSV][S3_READ] reason=sdk_worker error_type=%s -- S3 read failed", type(exc).__name__)
        raise domain_error(E_DOWNLOAD_FAILED, "download failed", error_type=type(exc).__name__) from None
