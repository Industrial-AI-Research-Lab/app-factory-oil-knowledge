import hashlib

import httpx
import pytest

from app.errors import ToolFailure
from app.signed_download import download_to_file

URL = "https://objects.test/index?X-Amz-Signature=secret"
BODY = b"index-bytes"
BODY_SHA256 = hashlib.sha256(BODY).hexdigest()


class BodyCutMidway(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"partial-"
        raise httpx.RemoteProtocolError(
            "peer closed connection without sending complete message body"
        )


@pytest.mark.asyncio
async def test_download_retries_after_storage_cuts_the_body_midway(
    httpx_mock, tmp_path
):
    httpx_mock.add_response(stream=BodyCutMidway())
    httpx_mock.add_response(content=BODY)
    target = tmp_path / "index"

    result = await download_to_file(
        URL, target, max_bytes=1024, expected_sha256=BODY_SHA256
    )

    assert target.read_bytes() == BODY
    assert (result.sha256, result.size_bytes) == (BODY_SHA256, len(BODY))
    assert len(httpx_mock.get_requests()) == 2


@pytest.mark.asyncio
async def test_download_retries_a_storage_5xx(httpx_mock, tmp_path):
    httpx_mock.add_response(status_code=503)
    httpx_mock.add_response(content=BODY)
    target = tmp_path / "index"

    result = await download_to_file(URL, target, max_bytes=1024)

    assert target.read_bytes() == BODY
    assert result.size_bytes == len(BODY)
    assert len(httpx_mock.get_requests()) == 2


@pytest.mark.asyncio
async def test_download_gives_up_after_the_last_attempt(httpx_mock, tmp_path):
    for _ in range(3):
        httpx_mock.add_exception(httpx.ReadTimeout("stalled"))

    with pytest.raises(ToolFailure) as caught:
        await download_to_file(URL, tmp_path / "index", max_bytes=1024)

    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"
    assert "(ReadTimeout)" in caught.value.public_message
    assert len(httpx_mock.get_requests()) == 3


@pytest.mark.asyncio
async def test_download_does_not_retry_a_rejected_signature(httpx_mock, tmp_path):
    httpx_mock.add_response(status_code=403)

    with pytest.raises(ToolFailure) as caught:
        await download_to_file(URL, tmp_path / "index", max_bytes=1024)

    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"
    assert len(httpx_mock.get_requests()) == 1


@pytest.mark.asyncio
async def test_download_does_not_retry_a_checksum_mismatch(httpx_mock, tmp_path):
    httpx_mock.add_response(content=b"other-bytes")

    with pytest.raises(ToolFailure) as caught:
        await download_to_file(
            URL, tmp_path / "index", max_bytes=1024, expected_sha256=BODY_SHA256
        )

    assert caught.value.code == "SOURCE_CHECKSUM_MISMATCH"
    assert len(httpx_mock.get_requests()) == 1


@pytest.mark.asyncio
async def test_download_does_not_retry_a_body_above_the_limit(httpx_mock, tmp_path):
    httpx_mock.add_response(content=BODY)

    with pytest.raises(ToolFailure) as caught:
        await download_to_file(URL, tmp_path / "index", max_bytes=len(BODY) - 1)

    assert caught.value.code == "SOURCE_TOO_LARGE"
    assert len(httpx_mock.get_requests()) == 1
