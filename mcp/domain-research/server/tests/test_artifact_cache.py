import asyncio
import hashlib

import httpx
import pytest
from app.artifact_cache import download_bytes
from app.errors import ToolFailure
from app.web_source_transport import download_bundle

URL = "https://objects.test/artifact?X-Amz-Signature=secret"
BODY = b"index bytes"
SHA256 = hashlib.sha256(BODY).hexdigest()


class Storage:
    def __init__(self, body: bytes = BODY, etag: str = '"etag-1"') -> None:
        self.body = body
        self.etag = etag
        self.status_code = 200
        self.full_gets = 0
        self.probes = 0

    def respond(self, request: httpx.Request) -> httpx.Response:
        if self.status_code != 200:
            return httpx.Response(self.status_code)
        if request.headers.get("Range") == "bytes=0-0":
            self.probes += 1
            return httpx.Response(
                206,
                content=self.body[:1],
                headers={
                    "ETag": self.etag,
                    "Content-Range": f"bytes 0-0/{len(self.body)}",
                },
            )
        self.full_gets += 1
        return httpx.Response(200, content=self.body, headers={"ETag": self.etag})


@pytest.fixture
def storage(httpx_mock):
    served = Storage()
    httpx_mock.add_callback(served.respond, is_reusable=True, is_optional=True)
    return served


async def read(url: str = URL, expected_sha256: str | None = SHA256) -> bytes:
    return await download_bytes(url, max_bytes=1024, expected_sha256=expected_sha256)


@pytest.mark.asyncio
async def test_second_read_of_a_pinned_artifact_is_served_from_the_cache(storage):
    assert await read() == BODY
    assert await read() == BODY

    assert (storage.full_gets, storage.probes) == (1, 1)


@pytest.mark.asyncio
async def test_cache_hit_needs_the_callers_url_to_reach_the_same_object(storage):
    await read()
    storage.etag = '"etag-2"'

    assert await read() == BODY
    assert storage.full_gets == 2


@pytest.mark.asyncio
async def test_cached_artifact_is_not_served_to_a_refused_url(storage):
    await read()
    storage.status_code = 403

    with pytest.raises(ToolFailure, match="SOURCE_DOWNLOAD_FAILED"):
        await read()


@pytest.mark.asyncio
async def test_checksum_mismatch_leaves_nothing_in_the_cache(storage):
    storage.body = b"tampered"
    with pytest.raises(ToolFailure, match="SOURCE_CHECKSUM_MISMATCH"):
        await read()
    storage.body = BODY

    assert await read() == BODY
    assert (storage.full_gets, storage.probes) == (2, 0)


@pytest.mark.asyncio
async def test_concurrent_reads_of_one_artifact_download_it_once(storage):
    results = await asyncio.gather(read(), read(), read())

    assert results == [BODY, BODY, BODY]
    assert storage.full_gets == 1


@pytest.mark.asyncio
async def test_unpinned_reads_are_never_cached(storage, artifact_cache_directory):
    await read(expected_sha256=None)
    await read(expected_sha256=None)

    assert (storage.full_gets, storage.probes) == (2, 0)
    assert not artifact_cache_directory.exists() or not any(
        artifact_cache_directory.iterdir()
    )


@pytest.mark.asyncio
async def test_reading_one_saved_bundle_twice_downloads_it_once():
    served = Storage()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(served.respond)
    ) as client:
        for _ in range(2):
            payload = await download_bundle(
                client, URL, max_bytes=1024, expected_sha256=SHA256
            )
            assert payload == BODY

    assert served.full_gets == 1


@pytest.mark.asyncio
async def test_cache_evicts_the_least_recently_used_artifact_beyond_its_budget(
    storage, monkeypatch
):
    monkeypatch.setenv("ARTIFACT_CACHE_MAX_BYTES", str(len(BODY)))
    await read()
    other = b"other bytes"
    storage.body = other
    await read(expected_sha256=hashlib.sha256(other).hexdigest())
    storage.body = BODY

    await read()

    assert storage.full_gets == 3


@pytest.mark.asyncio
async def test_artifact_being_rechecked_survives_another_call_evicting(monkeypatch):
    monkeypatch.setenv("ARTIFACT_CACHE_MAX_BYTES", str(len(BODY)))
    other = b"other bytes"
    probe_started = asyncio.Event()
    release_probe = asyncio.Event()
    hold_probe = False

    async def respond(request: httpx.Request) -> httpx.Response:
        body = other if request.url.path.endswith("/other") else BODY
        if request.headers.get("Range") == "bytes=0-0":
            if hold_probe and body is BODY:
                probe_started.set()
                await release_probe.wait()
            return httpx.Response(
                206,
                content=body[:1],
                headers={"ETag": '"same"', "Content-Range": f"bytes 0-0/{len(body)}"},
            )
        return httpx.Response(200, content=body, headers={"ETag": '"same"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await download_bytes(URL, max_bytes=1024, expected_sha256=SHA256, client=client)
        hold_probe = True
        recheck = asyncio.create_task(
            download_bytes(URL, max_bytes=1024, expected_sha256=SHA256, client=client)
        )
        await probe_started.wait()
        await download_bytes(
            "https://objects.test/other?X-Amz-Signature=secret",
            max_bytes=1024,
            expected_sha256=hashlib.sha256(other).hexdigest(),
            client=client,
        )
        release_probe.set()

        assert await recheck == BODY


@pytest.mark.asyncio
async def test_lock_tables_are_emptied_once_no_call_holds_the_artifact(storage):
    from app import artifact_cache

    await read()

    assert SHA256 not in artifact_cache._leases
    assert SHA256 not in artifact_cache._locks


@pytest.mark.asyncio
async def test_stale_partial_download_is_removed_on_the_next_call(
    storage, artifact_cache_directory
):
    artifact_cache_directory.mkdir()
    stale = artifact_cache_directory / f"{'b' * 64}.{'0' * 32}.part"
    stale.write_bytes(b"x" * 100)

    await read()

    assert not stale.exists()


@pytest.mark.asyncio
async def test_partial_of_a_download_in_flight_is_kept(
    storage, artifact_cache_directory
):
    from app import artifact_cache

    artifact_cache_directory.mkdir()
    held = artifact_cache_directory / f"{'b' * 64}.{'0' * 32}.part"
    held.write_bytes(b"x")
    artifact_cache._leases["b" * 64] = 1
    try:
        await read()
    finally:
        del artifact_cache._leases["b" * 64]

    assert held.exists()


@pytest.mark.asyncio
async def test_cancelled_download_leaves_no_partial_behind(artifact_cache_directory):
    class DelayedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.02)
            yield b"x"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, stream=DelayedStream())
        )
    ) as client:
        with pytest.raises(ToolFailure, match="SOURCE_DOWNLOAD_FAILED"):
            await download_bundle(
                client,
                URL,
                max_bytes=10,
                expected_sha256="0" * 64,
                timeout_seconds=0.001,
            )

    assert list(artifact_cache_directory.glob("*.part")) == []
