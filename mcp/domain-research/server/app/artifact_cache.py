"""Local copies of signed-URL artifacts, kept between calls by checksum.

Search, fragment reads, fact validation and card tools all reopen the same index
or bundle; without this every call downloaded it whole (173 MiB for 40 books).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import Settings
from .http_io import temporary_call_directory
from .signed_download import (
    download_to_file,
    probe_object,
    validated_max_bytes,
    validated_sha256,
)

logger = logging.getLogger(__name__)

_locks: dict[str, asyncio.Lock] = {}
_leases: dict[str, int] = {}
_PARTIAL_NAME = re.compile(r"([0-9a-f]{64})\.[0-9a-f]{32}\.part")


@dataclass(frozen=True)
class LocalArtifact:
    path: Path
    sha256: str
    size_bytes: int


@asynccontextmanager
async def local_artifact(
    url: str,
    *,
    max_bytes: int,
    expected_sha256: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[LocalArtifact]:
    """A verified read-only file with the object's bytes, valid inside the block.

    Only a checksum-pinned object is cached. A cached copy is reused only after the
    caller's own URL answers for the same object (ETag and size), so a checksum
    alone never grants access to bytes another caller downloaded.
    """
    validated_max_bytes(max_bytes)
    if expected_sha256 is None:
        with temporary_call_directory() as directory:
            path = directory / "artifact"
            downloaded = await download_to_file(
                url, path, max_bytes=max_bytes, client=client
            )
            yield LocalArtifact(path, downloaded.sha256, downloaded.size_bytes)
        return

    sha256 = validated_sha256(expected_sha256)
    settings = Settings.from_env()
    root = _cache_root(settings)
    # Leased before the first await: another call finishing while this one waits
    # on the network must not evict the copy it is about to hand out.
    _leases[sha256] = _leases.get(sha256, 0) + 1
    try:
        async with _locks.setdefault(sha256, asyncio.Lock()):
            artifact = await _reuse(root, sha256, url, max_bytes, client)
            if artifact is None:
                artifact = await _fetch(root, sha256, url, max_bytes, client)
        yield artifact
    finally:
        _release(sha256)
        _evict(root, settings.artifact_cache_max_bytes)


async def download_bytes(
    url: str,
    *,
    max_bytes: int,
    expected_sha256: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bytes:
    async with local_artifact(
        url, max_bytes=max_bytes, expected_sha256=expected_sha256, client=client
    ) as artifact:
        return await asyncio.to_thread(artifact.path.read_bytes)


def _cache_root(settings: Settings) -> Path:
    configured = settings.artifact_cache_dir
    return Path(configured or Path(tempfile.gettempdir()) / "domain-research-artifacts")


def _release(sha256: str) -> None:
    # Every holder and waiter of the lock carries a lease, so at zero nobody
    # references the lock and both entries can go.
    _leases[sha256] -= 1
    if _leases[sha256] == 0:
        del _leases[sha256]
        _locks.pop(sha256, None)


async def _reuse(
    root: Path,
    sha256: str,
    url: str,
    max_bytes: int,
    client: httpx.AsyncClient | None,
) -> LocalArtifact | None:
    path = root / sha256
    try:
        recorded = json.loads((root / f"{sha256}.json").read_text(encoding="utf-8"))
        size = path.stat().st_size
    except (OSError, ValueError):
        return None
    if (
        size != recorded.get("size_bytes")
        or not recorded.get("etag")
        or size > max_bytes
    ):
        return None
    probe = await probe_object(url, client=client)
    if probe is None or (probe.etag, probe.size_bytes) != (recorded["etag"], size):
        logger.info(
            "[ARTIFACT_CACHE] sha256=%s — caller's object differs or did not answer; downloading",
            sha256,
        )
        return None
    try:
        os.utime(path)
    except OSError:
        return None
    logger.info("[ARTIFACT_CACHE] sha256=%s bytes=%d — reused", sha256, size)
    return LocalArtifact(path, sha256, size)


async def _fetch(
    root: Path,
    sha256: str,
    url: str,
    max_bytes: int,
    client: httpx.AsyncClient | None,
) -> LocalArtifact:
    root.mkdir(parents=True, exist_ok=True)
    partial = root / f"{sha256}.{uuid.uuid4().hex}.part"
    try:
        downloaded = await download_to_file(
            url, partial, max_bytes=max_bytes, expected_sha256=sha256, client=client
        )
        (root / f"{sha256}.json").write_text(
            json.dumps({"etag": downloaded.etag, "size_bytes": downloaded.size_bytes}),
            encoding="utf-8",
        )
        os.replace(partial, root / sha256)
    finally:
        _discard(partial)
    return LocalArtifact(root / sha256, sha256, downloaded.size_bytes)


def _discard(path: Path) -> None:
    # A partial a dying process or a cancelled write still holds is swept on
    # a later call instead of failing this one.
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _evict(root: Path, budget_bytes: int) -> None:
    # Runs on the event loop on purpose: a lease is taken on the loop too, so an
    # entry cannot be leased between the check below and its removal.
    try:
        names = list(root.iterdir())
    except OSError:
        return
    entries = []
    for path in names:
        partial = _PARTIAL_NAME.fullmatch(path.name)
        if partial is not None and not _leases.get(partial.group(1)):
            _discard(path)
        elif len(path.name) == 64 and path.is_file():
            entries.append((path.stat().st_mtime_ns, path))
    total = sum(path.stat().st_size for _, path in entries)
    for _, path in sorted(entries):
        if total <= budget_bytes:
            break
        if _leases.get(path.name):
            continue
        size = path.stat().st_size
        path.unlink(missing_ok=True)
        (root / f"{path.name}.json").unlink(missing_ok=True)
        total -= size
        logger.info("[ARTIFACT_CACHE] sha256=%s bytes=%d — evicted", path.name, size)
