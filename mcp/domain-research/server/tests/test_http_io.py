import hashlib
import json

import httpx
import pytest
from app.artifact_cache import download_bytes
from app.http_io import ToolFailure, temporary_call_directory


class ReadForbiddenStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        raise AssertionError("response body must not be read")
        yield b""


@pytest.mark.asyncio
async def test_download_rejects_body_above_limit(httpx_mock):
    httpx_mock.add_response(content=b"12345")

    with pytest.raises(ToolFailure, match="SOURCE_TOO_LARGE"):
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=4,
        )


@pytest.mark.asyncio
async def test_download_rejects_encoded_body_before_reading_it(httpx_mock):
    httpx_mock.add_response(
        headers={"Content-Encoding": "gzip"},
        stream=ReadForbiddenStream(),
    )

    with pytest.raises(ToolFailure, match="SOURCE_ENCODING_UNSUPPORTED"):
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=10,
        )


@pytest.mark.asyncio
async def test_download_rejects_checksum_mismatch(httpx_mock):
    httpx_mock.add_response(content=b"payload")

    with pytest.raises(ToolFailure, match="SOURCE_CHECKSUM_MISMATCH"):
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=7,
            expected_sha256="0" * 64,
        )


@pytest.mark.asyncio
async def test_download_failure_redacts_signed_url_from_logs_and_result(
    httpx_mock,
):
    httpx_mock.add_response(status_code=503, is_reusable=True)

    with pytest.raises(ToolFailure) as caught:
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=10,
        )

    published = json.dumps(caught.value.as_result())
    exposed = f"{caught.value}\n{published}"
    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"
    assert "objects.test/in" in caught.value.public_message
    assert "X-Amz-Signature" not in exposed
    assert "secret" not in exposed


def test_each_call_gets_a_disposable_directory():
    with temporary_call_directory() as outer_directory:
        marker = outer_directory / "marker"
        marker.write_bytes(b"call one")

        with (
            pytest.raises(RuntimeError, match="tool failed"),
            temporary_call_directory() as nested_directory,
        ):
            assert nested_directory != outer_directory
            assert not (nested_directory / "marker").exists()
            raise RuntimeError("tool failed")

        assert not nested_directory.exists()

    assert not outer_directory.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("max_bytes", [None, 0, -1, "4", True])
async def test_download_rejects_invalid_size_limit(httpx_mock, max_bytes):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=max_bytes,
        )


@pytest.mark.asyncio
async def test_download_accepts_body_at_exact_limit(httpx_mock):
    httpx_mock.add_response(content=b"1234")

    result = await download_bytes(
        "https://objects.test/in?X-Amz-Signature=secret",
        max_bytes=4,
    )

    assert result == b"1234"


@pytest.mark.asyncio
@pytest.mark.parametrize("expected_sha256", ["", "0" * 63, "z" * 64, 123])
async def test_download_rejects_malformed_checksum(
    httpx_mock,
    expected_sha256,
):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await download_bytes(
            "https://objects.test/in?X-Amz-Signature=secret",
            max_bytes=10,
            expected_sha256=expected_sha256,
        )


@pytest.mark.asyncio
async def test_download_accepts_matching_checksum(httpx_mock):
    payload = b"payload"
    httpx_mock.add_response(content=payload)

    result = await download_bytes(
        "https://objects.test/in?X-Amz-Signature=secret",
        max_bytes=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest().upper(),
    )

    assert result == payload


@pytest.mark.asyncio
async def test_download_uses_configured_request_timeout(httpx_mock, monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "17.5")
    httpx_mock.add_response(content=b"payload")

    await download_bytes(
        "https://objects.test/in?X-Amz-Signature=secret",
        max_bytes=7,
    )

    timeout = httpx_mock.get_request().extensions["timeout"]
    assert set(timeout.values()) == {17.5}
