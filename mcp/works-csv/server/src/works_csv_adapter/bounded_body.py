"""Reading a response body under the download limits: the size cap, one monotonic deadline, safe errors."""

import logging
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from contextvars import ContextVar

from .config import E_DOWNLOAD_FAILED, E_LIMIT_DOWNLOAD, MAX_DOWNLOAD_BYTES
from .errors import CsvDomainError, domain_error

__all__ = ("check_declared_length", "close_quietly", "drain", "remaining")

_CHUNK = 65536  # larger reads are faster; smaller ones notice the size limit and deadline sooner
logger = logging.getLogger(__name__)
_cleanup_diagnostics: ContextVar[dict | None] = ContextVar("body_cleanup_diagnostics", default=None)


@contextmanager
def capture_body_cleanup():
    """Collect body-close diagnostics for one worker response, independently of the operation outcome."""
    diagnostics = {}
    token = _cleanup_diagnostics.set(diagnostics)
    try:
        yield diagnostics
    finally:
        _cleanup_diagnostics.reset(token)


def remaining(deadline: float) -> float:
    """Time left in the download budget, or the safe timeout error."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise domain_error(E_DOWNLOAD_FAILED, "download timed out")
    return left


def check_declared_length(raw: object) -> None:
    """Refuse a malformed, negative or oversized declared length before any byte is read."""
    try:
        size = int(str(raw).strip())
    except (ValueError, AttributeError):
        raise domain_error(E_DOWNLOAD_FAILED, "download failed") from None
    if size < 0:
        raise domain_error(E_DOWNLOAD_FAILED, "download failed")
    if size > MAX_DOWNLOAD_BYTES:
        raise domain_error(E_LIMIT_DOWNLOAD, "download too large")


def close_quietly(resource: object) -> None:
    """Close if possible; a failing close must not hide the result or the real error, so it is logged instead."""
    try:
        close: Callable | None = getattr(resource, "close", None)
        if callable(close):
            close()
    except Exception as exc:
        diagnostics = _cleanup_diagnostics.get()
        if diagnostics is None:
            logger.warning("[WORKS_CSV][DOWNLOAD] step=close error_type=%s -- close failed", type(exc).__name__)
        else:
            diagnostics["body_cleanup_error_type"] = type(exc).__name__[:64]


def _chunks(src: object) -> Iterable:
    """Use the first supported reader: requests `iter_content`, urllib3 `iter_chunks`, or `read`."""
    for name in ("iter_content", "iter_chunks"):
        method = getattr(src, name, None)
        if callable(method):
            return method(_CHUNK)
    reader = getattr(src, "read", None)
    if callable(reader):
        return iter(lambda: reader(_CHUNK), b"")
    raise domain_error(E_DOWNLOAD_FAILED, "download failed")


def _push(out: bytearray, chunk: object) -> None:
    if not chunk:
        return
    if isinstance(chunk, str):
        chunk = chunk.encode("utf-8")
    if not isinstance(chunk, (bytes, bytearray)):
        raise domain_error(E_DOWNLOAD_FAILED, "download failed")
    out.extend(chunk)
    if len(out) > MAX_DOWNLOAD_BYTES:
        raise domain_error(E_LIMIT_DOWNLOAD, "download too large")


def drain(src: object, deadline: float, *, arm: Callable[[float], object] | None = None) -> bytes:
    """Whole body as bytes, capped at MAX_DOWNLOAD_BYTES and the monotonic `deadline`.

    `arm`, when given, is called before each read with the time left; the HTTPS caller passes its own socket hook so a
    slow read cannot outlive the budget. Nothing is looked up on `src` to decide that: SDK bodies pass no `arm`.
    Domain errors pass through; any other failure becomes E_DOWNLOAD_FAILED without the original message, and its
    class name is logged and carried in `error_type`.
    """
    out = bytearray()
    try:
        chunks = iter(_chunks(src))
        while True:
            left = remaining(deadline)
            if arm is not None:
                arm(left)
            try:
                chunk = next(chunks)
            except StopIteration:
                break
            if time.monotonic() >= deadline:
                raise domain_error(E_DOWNLOAD_FAILED, "download timed out")
            _push(out, chunk)
    except CsvDomainError:
        raise
    except Exception as exc:
        logger.warning("[WORKS_CSV][DOWNLOAD] step=drain error_type=%s -- body read failed", type(exc).__name__)
        raise domain_error(E_DOWNLOAD_FAILED, "download failed", error_type=type(exc).__name__) from None
    return bytes(out)
