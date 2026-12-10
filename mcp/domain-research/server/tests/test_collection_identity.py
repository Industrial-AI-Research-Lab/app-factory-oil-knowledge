import hashlib
import json

import pytest
from app.collection.query import inspect_collection_impl, query_collection_impl
from app.errors import ToolFailure
from collection_query_test_support import collection_payload


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["inspect", "query"])
async def test_collection_checksum_mismatch_rejects_before_open(httpx_mock, operation):
    httpx_mock.add_response(
        url="https://objects.test/collection", content=b"not sqlite"
    )
    with pytest.raises(ToolFailure) as caught:
        if operation == "inspect":
            await inspect_collection_impl(
                "https://objects.test/collection", expected_collection_sha256="a" * 64
            )
        else:
            await query_collection_impl(
                "https://objects.test/collection",
                "SELECT 1",
                expected_collection_sha256="a" * 64,
            )
    assert caught.value.code == "SOURCE_CHECKSUM_MISMATCH"


@pytest.mark.asyncio
async def test_query_upload_and_inspection_report_actual_identity(httpx_mock, tmp_path):
    payload = collection_payload(tmp_path)
    digest = hashlib.sha256(payload).hexdigest()
    httpx_mock.add_response(
        url="https://objects.test/collection", content=payload, is_reusable=True
    )
    httpx_mock.add_response(
        url="https://objects.test/result", method="PUT", status_code=200
    )
    inspection = await inspect_collection_impl(
        "https://objects.test/collection", digest
    )
    result = await query_collection_impl(
        "https://objects.test/collection",
        "SELECT node_id, source_id, fragment_id FROM nodes WHERE node_id = ?",
        ["node:one"],
        result_upload_url="https://objects.test/result",
        expected_collection_sha256=digest,
    )
    uploaded = httpx_mock.get_requests(method="PUT")[0].content
    stored = json.loads(uploaded)
    assert inspection.collection_sha256 == result.collection_sha256 == digest
    assert result.sha256 == hashlib.sha256(uploaded).hexdigest()
    assert result.size_bytes == len(uploaded)
    assert stored["parameters"] == ["node:one"]
    assert stored["collection_sha256"] == digest
    assert stored["rows"][0]["node_id"] == "node:one"
