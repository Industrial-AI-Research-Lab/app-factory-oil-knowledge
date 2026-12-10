"""Store normalized CSV in S3 and return a presigned download link.

The bucket comes from operator config and must be on the allowlist; the key is generated here
(`<prefix>/<uuid>.csv`), never taken from the caller. The environment and the S3 client are read at
call time, so tests inject both.
"""

import logging
import io
import os
import re
import uuid
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import urlsplit

from .config import (
    WORKS_CSV_ALLOWED_S3_BUCKETS,
    E_LIMIT_DOWNLOAD,
    E_UPLOAD_FAILED,
    E_URL_FORBIDDEN,
    FETCH_TIMEOUT_SECONDS,
    MAX_DOWNLOAD_BYTES,
    PRESIGNED_URL_TTL_SECONDS,
    S3_RESULT_BUCKET,
    S3_RESULT_PREFIX,
)

__all__ = ("S3WriteClient", "upload_normalized_csv")

logger = logging.getLogger(__name__)


class UploadFailure(RuntimeError):
    def __init__(self, step, error_type):
        super().__init__(E_UPLOAD_FAILED)
        self.step = step
        self.error_type = error_type


def _refused(step: str, reason: str) -> None:
    """Log a refused branch as fields: `step` and `reason` are arguments, never formatted into the message."""
    logger.warning("[WORKS_CSV][UPLOAD] step=%s reason=%s -- upload refused", step, reason)


def _upload_failed(step: str, exc: BaseException) -> RuntimeError:
    """E_UPLOAD_FAILED for the caller; the log gets the step and the exception class, never the message."""
    logger.warning("[WORKS_CSV][UPLOAD] step=%s error_type=%s -- upload failed", step, type(exc).__name__)
    from .errors import exception_kind

    return UploadFailure(step, exception_kind(exc))


class S3WriteClient(Protocol):
    """The part of the boto3 S3 client used here. Parameter names are boto3's own (CapWords), so they stay."""

    def put_object(self, *, Bucket: str, Key: str, Body: object, ContentType: str = "") -> object:
        ...

    def generate_presigned_url(self, ClientMethod: str, Params: object = None, ExpiresIn: int = 3600) -> str:
        """Sign a GET URL locally, without any network call."""
        ...

    def delete_object(self, *, Bucket: str, Key: str) -> object:
        ...


_DEFAULT_PREFIX = "normalized"
_CONTENT_TYPE = "text/csv; charset=utf-8"
_PREFIX_SEGMENT_RE = re.compile(r"[A-Za-z0-9._-]+")


def _fail(code: str, hint: str, *, step: str = "config", reason: str | None = None) -> ValueError:
    """Build `ValueError("<code>: <hint>")`; the hint must never contain input values or secrets."""
    error = ValueError(f"{code}: {hint}")
    error.step = step
    error.reason = reason
    return error


def _invalid_prefix() -> ValueError:
    _refused("config", "invalid_prefix")
    return _fail(E_UPLOAD_FAILED, "invalid prefix", reason="invalid_prefix")


def _sanitize_prefix(raw: object) -> str:
    """Return the S3 key prefix: `normalized` if unset or blank, else the validated value.

    Rejects absolute keys, traversal, backslashes, control characters and a leading or trailing slash.
    Raises `ValueError` (`E_UPLOAD_FAILED`).
    """
    if raw is None:
        return _DEFAULT_PREFIX
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise _invalid_prefix() from None
    text = raw.strip()
    if not text:
        return _DEFAULT_PREFIX
    for segment in text.split("/"):
        if segment in (".", "..") or _PREFIX_SEGMENT_RE.fullmatch(segment) is None:
            raise _invalid_prefix() from None
    return text


def _parse_allowlist(raw: object) -> frozenset[str]:
    """Parse a comma-separated bucket allowlist; a missing or non-string value gives an empty set (deny all)."""
    if not isinstance(raw, str):
        return frozenset()
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


def _require_https_url(raw: object) -> str:
    """Return the provider URL if it is a plain `https://` link to an object, else raise `E_UPLOAD_FAILED`.

    Checked lexically, no network. `http` is refused because the signed query string is a bearer
    credential; credentials, a fragment, a missing host and a bare `/` path are refused too.
    """
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise RuntimeError(E_UPLOAD_FAILED)
    text = raw.strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        raise RuntimeError(E_UPLOAD_FAILED) from None
    if (
        parts.scheme != "https"
        or not text.startswith("https://")
        or parts.username
        or parts.password
        or parts.fragment
        or not parts.hostname
        or parts.path in ("", "/")
    ):
        raise RuntimeError(E_UPLOAD_FAILED)
    return text


def upload_normalized_csv(
    content: str | io.BufferedIOBase,
    *,
    environ: Mapping[str, str] | None = None,
    s3_client: S3WriteClient | None = None,
) -> str:
    """Upload canonical CSV text and return an https presigned GET link.

    `environ` and `s3_client` are test seams. Raises `ValueError` for bad content or config
    (`E_UPLOAD_FAILED`, `E_LIMIT_DOWNLOAD`, `E_URL_FORBIDDEN`) and `RuntimeError`
    (`E_UPLOAD_FAILED`) for provider or link failures; if the link is unusable the object is deleted.
    """
    if isinstance(content, bool) or not isinstance(content, (str, io.BufferedIOBase)):
        _refused("content", "invalid_type")
        raise _fail(E_UPLOAD_FAILED, "invalid content", step="content", reason="invalid_type") from None
    try:
        if isinstance(content, str):
            payload = content.encode("utf-8")
            size = len(payload)
        else:
            content.seek(0, io.SEEK_END)
            size = content.tell()
            content.seek(0)
            payload = content
    except Exception as exc:
        logger.warning("[WORKS_CSV][UPLOAD] step=%s error_type=%s -- upload refused", "encode", type(exc).__name__)
        error = _fail(E_UPLOAD_FAILED, "invalid content", step="encode")
        error.error_type = type(exc).__name__
        raise error from None
    if size > MAX_DOWNLOAD_BYTES:
        _refused("content", "payload_too_large")
        raise _fail(E_LIMIT_DOWNLOAD, "payload too large", step="content", reason="payload_too_large") from None
    env: Mapping[str, str] = environ if environ is not None else os.environ
    try:
        bucket_raw = env.get(S3_RESULT_BUCKET)
        prefix_raw = env.get(S3_RESULT_PREFIX)
        allow_raw = env.get(WORKS_CSV_ALLOWED_S3_BUCKETS)
    except Exception as exc:
        raise _upload_failed("env", exc) from None
    if not isinstance(bucket_raw, str) or not bucket_raw.strip():
        _refused("config", "missing_bucket")
        raise _fail(E_UPLOAD_FAILED, "missing result bucket", reason="missing_bucket") from None
    bucket = bucket_raw.strip()
    prefix = _sanitize_prefix(prefix_raw)
    allowlist = _parse_allowlist(allow_raw)
    if bucket not in allowlist:
        _refused("config", "bucket_not_allowlisted")
        raise _fail(E_URL_FORBIDDEN, "forbidden bucket", reason="bucket_not_allowlisted") from None
    try:
        suffix = uuid.uuid4().hex
    except Exception as exc:
        raise _upload_failed("key", exc) from None
    key = f"{prefix}/{suffix}.csv"
    if s3_client is not None:
        client: Any = s3_client
    else:
        try:
            import boto3  # lazy import, no import-time dependency
            from botocore.config import Config

            client = boto3.client(
                "s3",
                config=Config(
                    connect_timeout=FETCH_TIMEOUT_SECONDS,
                    read_timeout=FETCH_TIMEOUT_SECONDS,
                    retries={"max_attempts": 3, "mode": "standard"},
                    s3={"addressing_style": "path"},  # all S3 clients use path-style addressing
                ),
            )
        except Exception as exc:
            raise _upload_failed("client", exc) from None
    try:
        client.put_object(Bucket=bucket, Key=key, Body=payload, ContentType=_CONTENT_TYPE)
    except Exception as exc:
        raise _upload_failed("put", exc) from None
    try:
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=PRESIGNED_URL_TTL_SECONDS,
        )
        return _require_https_url(url)
    except Exception as exc:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except Exception as cleanup:
            logger.warning(
                "[WORKS_CSV][UPLOAD] step=%s error_type=%s -- uploaded object not deleted", "cleanup", type(cleanup).__name__
            )
        raise _upload_failed("presign", exc) from None
