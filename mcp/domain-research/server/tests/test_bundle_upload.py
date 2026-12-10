import httpx
import pytest
from test_web_snapshot import Transports, evidence_for, request, snapshot, urls

from app.errors import ToolFailure
from app.web_source_transport import upload_bundle

URL = "https://objects.test/bundle?X-Amz-Signature=secret"


class FlakyStorage:
    def __init__(self, statuses: list[int]) -> None:
        self.statuses = list(statuses)
        self.puts: list[bytes] = []

    def respond(self, http_request: httpx.Request) -> httpx.Response:
        self.puts.append(http_request.content)
        return httpx.Response(self.statuses.pop(0) if self.statuses else 200)


@pytest.mark.asyncio
async def test_bundle_upload_retries_a_storage_5xx():
    storage = FlakyStorage([503])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(storage.respond)
    ) as client:
        await upload_bundle(client, URL, b"bundle", request_id="snap-1")

    assert storage.puts == [b"bundle", b"bundle"]


@pytest.mark.asyncio
async def test_bundle_upload_failure_names_the_http_status():
    storage = FlakyStorage([503, 503, 503])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(storage.respond)
    ) as client:
        with pytest.raises(ToolFailure) as caught:
            await upload_bundle(client, URL, b"bundle")

    assert caught.value.code == "UPLOAD_FAILED"
    assert "(HTTP 503)" in caught.value.public_message
    assert "X-Amz-Signature" not in caught.value.public_message
    assert len(storage.puts) == 3


@pytest.mark.asyncio
async def test_bundle_upload_does_not_retry_a_rejected_signature():
    storage = FlakyStorage([403])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(storage.respond)
    ) as client:
        with pytest.raises(ToolFailure, match="UPLOAD_FAILED"):
            await upload_bundle(client, URL, b"bundle")

    assert len(storage.puts) == 1


class StorageHiccup(Transports):
    def __init__(self) -> None:
        super().__init__()
        self.put_statuses = [503]

    def _object(self, http_request):
        if http_request.method == "PUT" and self.put_statuses:
            return httpx.Response(self.put_statuses.pop(0))
        return super()._object(http_request)


@pytest.mark.asyncio
async def test_snapshot_is_saved_after_one_storage_error_without_extracting_again():
    transports = StorageHiccup()

    result = await snapshot(transports, request(evidence_for(urls(3))))

    assert result.status == "ok" and len(result.source_ids) == 3
    assert len(transports.uploads) == 1
    assert len(transports.extract_requests) == 1
