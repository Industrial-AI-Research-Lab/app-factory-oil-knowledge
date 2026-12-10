import httpx
import pytest

from app.errors import ToolFailure
from app.artifact_cache import download_bytes


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 500])
async def test_download_failure_names_http_status_without_signed_url(
    monkeypatch, status
):
    async def respond(request):
        return httpx.Response(status, request=request)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(respond), **kw),
    )
    with pytest.raises(ToolFailure) as caught:
        await download_bytes(
            "https://objects.test/source?X-Amz-Signature=secret", max_bytes=10
        )
    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"
    assert f"HTTP {status}" in caught.value.public_message
    assert "secret" not in caught.value.public_message
