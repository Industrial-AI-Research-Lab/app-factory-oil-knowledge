import httpx
import pytest

from shared_code import presign_get_and_put as storage

UPLOAD_URL = "https://objects.test/out?X-Amz-Signature=secret"
DOWNLOAD_URL = "https://objects.test/in?X-Amz-Signature=secret"


@pytest.fixture(autouse=True)
def storage_origins(monkeypatch):
    monkeypatch.setenv("UPLOAD_ALLOWED_ORIGINS", "https://objects.test")
    monkeypatch.setenv("DOWNLOAD_ALLOWED_ORIGINS", "https://objects.test")
    monkeypatch.delenv("ALLOW_INSECURE_OBJECT_STORAGE", raising=False)


@pytest.fixture
def mocked_http(monkeypatch):
    requests = []
    responses = {}
    original_client = httpx.AsyncClient

    def respond(request):
        requests.append(request)
        return responses.get(request.method, httpx.Response(200, content=b"test data"))

    def client(*args, **kwargs):
        assert kwargs.get("follow_redirects") is False
        kwargs["transport"] = httpx.MockTransport(respond)
        return original_client(*args, **kwargs)

    monkeypatch.setattr(storage.httpx, "AsyncClient", client)
    return requests, responses


@pytest.mark.asyncio
async def test_upload_refuses_a_url_outside_the_storage_origins(mocked_http):
    requests, _ = mocked_http
    with pytest.raises(ValueError, match="not allowed"):
        await storage.upload_document("https://elsewhere.test/out?sig=1", b"# doc", "text/markdown")
    assert requests == []


@pytest.mark.asyncio
async def test_upload_refuses_every_url_when_no_origin_is_configured(mocked_http, monkeypatch):
    requests, _ = mocked_http
    monkeypatch.delenv("UPLOAD_ALLOWED_ORIGINS")
    with pytest.raises(ValueError, match="not allowed"):
        await storage.upload_document(UPLOAD_URL, b"# doc", "text/markdown")
    assert requests == []


@pytest.mark.asyncio
async def test_upload_does_not_follow_a_redirect(mocked_http):
    requests, responses = mocked_http
    responses["PUT"] = httpx.Response(307, headers={"Location": "https://elsewhere.test/collect"})

    with pytest.raises(httpx.HTTPStatusError):
        await storage.upload_document(UPLOAD_URL, b"# doc", "text/markdown")

    assert [str(req.url) for req in requests] == [UPLOAD_URL]


@pytest.mark.asyncio
async def test_upload_sends_the_content_to_an_allowed_origin(mocked_http):
    requests, _ = mocked_http
    await storage.upload_document(UPLOAD_URL, b"# doc", "text/markdown")
    assert requests[0].content == b"# doc"
    assert requests[0].headers["Content-Type"] == "text/markdown"


@pytest.mark.asyncio
@pytest.mark.parametrize("content_type", [
    "application/jsonl",
    "application/x-ndjson",
    "application/ndjson",
    "text/plain",
    "application/octet-stream",
])
async def test_upload_preserves_signed_content_type(mocked_http, content_type):
    requests, _ = mocked_http
    await storage.upload_document(UPLOAD_URL, b'{"part":1}\n', content_type)
    assert requests[0].headers["Content-Type"] == content_type


@pytest.mark.asyncio
async def test_upload_refuses_empty_content_type(mocked_http):
    requests, _ = mocked_http
    with pytest.raises(ValueError, match="content_type"):
        await storage.upload_document(UPLOAD_URL, b"data", "")
    assert requests == []


@pytest.mark.asyncio
async def test_upload_refuses_http_by_default(mocked_http, monkeypatch):
    requests, _ = mocked_http
    monkeypatch.setenv("UPLOAD_ALLOWED_ORIGINS", "http://objects.test")
    with pytest.raises(ValueError, match="not allowed"):
        await storage.upload_document("http://objects.test/out", b"data", "text/plain")
    assert requests == []


@pytest.mark.asyncio
async def test_upload_allows_configured_http_only_in_insecure_mode(mocked_http, monkeypatch):
    requests, _ = mocked_http
    monkeypatch.setenv("UPLOAD_ALLOWED_ORIGINS", "http://objects.test")
    monkeypatch.setenv("ALLOW_INSECURE_OBJECT_STORAGE", "true")
    await storage.upload_document("http://objects.test/out", b"data", "text/plain")
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_download_returns_raw_bytes(mocked_http):
    requests, responses = mocked_http
    responses["GET"] = httpx.Response(200, content=b"\x00PDF\xff")
    assert await storage.download_file(DOWNLOAD_URL) == b"\x00PDF\xff"
    assert [r.method for r in requests] == ["GET"]


@pytest.mark.asyncio
async def test_download_refuses_outside_origin(mocked_http):
    requests, _ = mocked_http
    with pytest.raises(ValueError, match="not allowed"):
        await storage.download_file("https://elsewhere.test/document")
    assert requests == []


@pytest.mark.asyncio
async def test_download_does_not_follow_redirect(mocked_http):
    requests, responses = mocked_http
    responses["GET"] = httpx.Response(302, headers={"Location": "https://elsewhere.test/collect"})
    with pytest.raises(RuntimeError, match="Redirects"):
        await storage.download_file(DOWNLOAD_URL)
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_download_enforces_size_limit(mocked_http):
    _, responses = mocked_http
    responses["GET"] = httpx.Response(200, content=b"123456")
    with pytest.raises(ValueError, match="exceeds"):
        await storage.download_file(DOWNLOAD_URL, max_bytes=5)


@pytest.mark.asyncio
async def test_download_rejects_oversized_content_length(mocked_http):
    _, responses = mocked_http
    responses["GET"] = httpx.Response(200, headers={"Content-Length": "1000"}, content=b"123456")
    with pytest.raises(ValueError, match="exceeds"):
        await storage.download_file(DOWNLOAD_URL, max_bytes=5)


@pytest.mark.asyncio
async def test_download_refuses_empty_file(mocked_http):
    _, responses = mocked_http
    responses["GET"] = httpx.Response(200, content=b"")
    with pytest.raises(ValueError, match="empty"):
        await storage.download_file(DOWNLOAD_URL)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "https://objects.test.evil.example/out",
    "https://objects.test:444/out",
    "https://user:pass@objects.test/out",
    "ftp://objects.test/out",
])
async def test_upload_refuses_untrusted_url_variants(mocked_http, url):
    requests, _ = mocked_http
    with pytest.raises(ValueError, match="not allowed"):
        await storage.upload_document(url, b"data", "text/plain")
    assert requests == []
