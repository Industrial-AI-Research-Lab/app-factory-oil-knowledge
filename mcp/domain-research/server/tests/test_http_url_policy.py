import pytest
from app.artifact_cache import download_bytes
from app.http_io import ToolFailure


@pytest.mark.asyncio
async def test_download_rejects_plain_http_for_remote_hosts(httpx_mock):
    with pytest.raises(ToolFailure, match="URL_SCHEME_INVALID"):
        await download_bytes(
            "http://objects.test/in?X-Amz-Signature=secret",
            max_bytes=10,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/private",
        "https://127.1/private",
        "https://2130706433/private",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/private",
        "https://[::ffff:127.0.0.1]/private",
        "https://unrelated.test/object",
        "https://objects.test.evil/object",
        "https://objects.test.:443/object",
        "https://objects.test:8443/object",
    ],
)
async def test_download_rejects_destination_outside_storage_allowlist(
    httpx_mock,
    monkeypatch,
    url,
):
    monkeypatch.setenv("OBJECT_STORAGE_ALLOWED_ORIGINS", "https://objects.test")
    httpx_mock.add_response(url=url, content=b"unexpected", is_optional=True)

    with pytest.raises(ToolFailure) as caught:
        await download_bytes(url, max_bytes=10)

    assert caught.value.code == "URL_HOST_INVALID"


@pytest.mark.asyncio
async def test_download_rejects_object_io_when_allowlist_is_empty(
    httpx_mock,
    monkeypatch,
):
    monkeypatch.delenv("OBJECT_STORAGE_ALLOWED_ORIGINS", raising=False)
    httpx_mock.add_response(
        url="https://objects.test/object",
        content=b"unexpected",
        is_optional=True,
    )

    with pytest.raises(ToolFailure) as caught:
        await download_bytes("https://objects.test/object", max_bytes=10)

    assert caught.value.code == "URL_HOST_INVALID"


@pytest.mark.asyncio
async def test_download_does_not_follow_redirect_outside_storage_allowlist(
    httpx_mock,
    monkeypatch,
):
    monkeypatch.setenv("OBJECT_STORAGE_ALLOWED_ORIGINS", "https://objects.test")
    httpx_mock.add_response(
        url="https://objects.test/redirect",
        status_code=302,
        headers={"Location": "https://169.254.169.254/latest/meta-data"},
    )
    httpx_mock.add_response(
        url="https://169.254.169.254/latest/meta-data",
        content=b"unexpected",
        is_optional=True,
    )

    with pytest.raises(ToolFailure) as caught:
        await download_bytes("https://objects.test/redirect", max_bytes=10)

    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"
    assert [str(request.url) for request in httpx_mock.get_requests()] == [
        "https://objects.test/redirect"
    ]


@pytest.mark.asyncio
async def test_download_rejects_plain_http_for_loopback_by_default(
    httpx_mock,
    monkeypatch,
):
    monkeypatch.delenv("ALLOW_INSECURE_LOOPBACK", raising=False)

    with pytest.raises(ToolFailure, match="URL_SCHEME_INVALID"):
        await download_bytes(
            "http://127.0.0.1:8080/in?X-Amz-Signature=secret",
            max_bytes=7,
        )


@pytest.mark.asyncio
async def test_download_allows_plain_http_for_opted_in_loopback_tests(
    httpx_mock,
    monkeypatch,
):
    monkeypatch.setenv("ALLOW_INSECURE_LOOPBACK", "true")
    monkeypatch.setenv(
        "OBJECT_STORAGE_ALLOWED_ORIGINS",
        "http://127.0.0.1:8080",
    )
    httpx_mock.add_response(content=b"fixture")

    result = await download_bytes(
        "http://127.0.0.1:8080/in?X-Amz-Signature=secret",
        max_bytes=7,
    )

    assert result == b"fixture"


@pytest.mark.asyncio
async def test_download_allows_plain_http_for_opted_in_object_storage(
    httpx_mock,
    monkeypatch,
):
    monkeypatch.setenv("ALLOW_INSECURE_OBJECT_STORAGE", "true")
    monkeypatch.setenv(
        "OBJECT_STORAGE_ALLOWED_ORIGINS",
        "http://minio:9000",
    )
    httpx_mock.add_response(content=b"fixture")

    result = await download_bytes(
        "http://minio:9000/in?X-Amz-Signature=secret",
        max_bytes=7,
    )

    assert result == b"fixture"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "   ",
        123,
        "https://[bad",
        "https://objects.test:bad/in?X-Amz-Signature=secret",
        "https:// objects.test/in?X-Amz-Signature=secret",
        "https://objects.test/\ud800?X-Amz-Signature=secret",
        "https://objects.test/\x7f?X-Amz-Signature=secret",
    ],
)
async def test_download_rejects_invalid_url_value(httpx_mock, url):
    with pytest.raises(ToolFailure, match="URL_INVALID"):
        await download_bytes(url, max_bytes=10)
