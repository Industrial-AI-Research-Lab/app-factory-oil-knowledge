import hashlib

import pytest
from app.documents.search import read_document_fragments_impl
from app.errors import ToolFailure
from document_test_support import build_single_document, invalid_index_bytes


@pytest.mark.asyncio
async def test_read_rejects_unknown_fragment_id(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"known text",
        content_type="text/plain",
        filename="source.txt",
    )
    httpx_mock.add_response(content=index_bytes)

    with pytest.raises(ToolFailure, match="DOCUMENT_FRAGMENT_NOT_FOUND"):
        await read_document_fragments_impl(
            "https://objects.test/index",
            ["0" * 64],
        )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_read_rejects_index_checksum_mismatch(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"known text",
        content_type="text/plain",
        filename="source.txt",
    )
    httpx_mock.add_response(content=index_bytes)

    with pytest.raises(ToolFailure, match="SOURCE_CHECKSUM_MISMATCH"):
        await read_document_fragments_impl(
            "https://objects.test/index",
            ["0" * 64],
            expected_index_sha256="0" * 64,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fragment_text", "metadata_json"),
    [(None, "{}"), ("valid text", "null")],
)
async def test_read_rejects_index_with_invalid_fragment_fields(
    httpx_mock,
    tmp_path,
    fragment_text,
    metadata_json,
):
    index_bytes = invalid_index_bytes(
        tmp_path, text=fragment_text, metadata_json=metadata_json
    )
    httpx_mock.add_response(content=index_bytes)

    with pytest.raises(ToolFailure, match="DOCUMENT_INDEX_INVALID"):
        await read_document_fragments_impl(
            "https://objects.test/index",
            ["a" * 64],
            expected_index_sha256=hashlib.sha256(index_bytes).hexdigest(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("fragment_ids", [None, [], [""], ["not-a-sha256"]])
async def test_read_rejects_malformed_fragment_ids(fragment_ids):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await read_document_fragments_impl(
            "https://objects.test/index",
            fragment_ids,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("max_chars", [0, 8_001, True])
async def test_read_rejects_out_of_range_fragment_chars(max_chars):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await read_document_fragments_impl(
            "https://objects.test/index",
            ["a" * 64],
            max_chars_per_fragment=max_chars,
        )


@pytest.mark.asyncio
async def test_read_truncates_to_the_requested_characters(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"a long enough fragment text",
        content_type="text/plain",
        filename="source.txt",
    )
    fragment_id = hashlib.sha256(
        b"\x00".join((b"source", b"document", b"a long enough fragment text"))
    ).hexdigest()
    httpx_mock.add_response(content=index_bytes)

    result = await read_document_fragments_impl(
        "https://objects.test/index", [fragment_id], max_chars_per_fragment=6
    )

    assert result.fragments[0].text == "a long"
    assert result.fragments[0].truncated is True
