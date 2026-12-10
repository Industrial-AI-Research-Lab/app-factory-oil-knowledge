import hashlib
import json

import httpx
import pytest
from app.documents.search import search_documents_impl
from app.errors import ToolFailure
from document_test_support import build_single_document, invalid_index_bytes


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [None, "", "   ", "---"])
async def test_search_rejects_query_without_searchable_text(query):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await search_documents_impl("https://objects.test/index", query)


@pytest.mark.asyncio
async def test_search_rejects_oversized_query():
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await search_documents_impl("https://objects.test/index", "x" * 2_001)


@pytest.mark.asyncio
async def test_search_rejects_too_many_source_filters():
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await search_documents_impl(
            "https://objects.test/index",
            "query",
            source_ids=[f"source-{index}" for index in range(101)],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("source_ids", ["source", [""], [" padded"], [1]])
async def test_search_rejects_malformed_source_filters(source_ids):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await search_documents_impl(
            "https://objects.test/index", "query", source_ids=source_ids
        )


@pytest.mark.asyncio
async def test_unicode_query_matches_json_text(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        json.dumps(
            [{"text": "Измерено межфазное натяжение."}],
            ensure_ascii=False,
        ).encode(),
        content_type="application/json",
        filename="source.json",
    )
    httpx_mock.add_response(content=index_bytes)

    result = await search_documents_impl(
        "https://objects.test/index",
        "межфазное натяжение",
    )

    assert len(result.results) == 1
    assert "межфазное натяжение" in result.results[0].excerpt.casefold()


@pytest.mark.asyncio
async def test_searching_one_index_twice_downloads_it_once(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"searchable text",
        content_type="text/plain",
        filename="source.txt",
    )
    full_downloads = []

    def serve_index(request):
        if request.headers.get("Range") == "bytes=0-0":
            return httpx.Response(
                206,
                content=index_bytes[:1],
                headers={
                    "ETag": '"index"',
                    "Content-Range": f"bytes 0-0/{len(index_bytes)}",
                },
            )
        full_downloads.append(request)
        return httpx.Response(200, content=index_bytes, headers={"ETag": '"index"'})

    httpx_mock.add_callback(
        serve_index, url="https://objects.test/index", is_reusable=True
    )
    index_sha256 = hashlib.sha256(index_bytes).hexdigest()

    for _ in range(2):
        result = await search_documents_impl(
            "https://objects.test/index",
            "searchable",
            expected_index_sha256=index_sha256,
        )
        assert len(result.results) == 1
    assert len(full_downloads) == 1


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_search_rejects_index_checksum_mismatch(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"searchable text",
        content_type="text/plain",
        filename="source.txt",
    )
    httpx_mock.add_response(content=index_bytes)

    with pytest.raises(ToolFailure, match="SOURCE_CHECKSUM_MISMATCH"):
        await search_documents_impl(
            "https://objects.test/index",
            "searchable",
            expected_index_sha256="0" * 64,
        )


@pytest.mark.asyncio
async def test_search_rejects_index_with_invalid_fragment_fields(httpx_mock, tmp_path):
    index_bytes = invalid_index_bytes(tmp_path, text=None, with_fts=True)
    httpx_mock.add_response(content=index_bytes)

    with pytest.raises(ToolFailure, match="DOCUMENT_INDEX_INVALID"):
        await search_documents_impl(
            "https://objects.test/index",
            "searchable",
            expected_index_sha256=hashlib.sha256(index_bytes).hexdigest(),
        )


@pytest.mark.asyncio
async def test_search_rejects_truncated_index(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"searchable text",
        content_type="text/plain",
        filename="source.txt",
    )
    httpx_mock.add_response(content=index_bytes[:100])

    with pytest.raises(ToolFailure, match="DOCUMENT_INDEX_INVALID"):
        await search_documents_impl("https://objects.test/index", "searchable")


@pytest.mark.asyncio
async def test_search_accepts_one_and_twenty_result_limits(httpx_mock):
    records = "\n".join(
        json.dumps({"text": f"common term {index}"}) for index in range(21)
    ).encode()
    index_bytes = await build_single_document(
        httpx_mock,
        records,
        content_type="application/x-ndjson",
        filename="source.jsonl",
    )
    httpx_mock.add_response(content=index_bytes)
    one = await search_documents_impl("https://objects.test/index", "common", limit=1)
    httpx_mock.add_response(content=index_bytes)
    twenty = await search_documents_impl(
        "https://objects.test/index",
        "common",
        limit=20,
    )

    assert len(one.results) == 1
    assert len(twenty.results) == 20


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 21, True])
async def test_search_rejects_out_of_range_limit(limit):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await search_documents_impl(
            "https://objects.test/index",
            "query",
            limit=limit,
        )


@pytest.mark.asyncio
async def test_search_with_an_empty_source_filter_returns_nothing(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"searchable text",
        content_type="text/plain",
        filename="source.txt",
    )
    httpx_mock.add_response(content=index_bytes)

    result = await search_documents_impl(
        "https://objects.test/index", "searchable", source_ids=[]
    )

    assert result.results == []


@pytest.mark.asyncio
async def test_descriptive_query_finds_fragment_without_every_word(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock,
        b"Recipe Alpha contains Surfactant A. Interfacial tension was 0.12 mN/m.",
        content_type="text/plain",
        filename="sample-a.txt",
    )
    httpx_mock.add_response(content=index_bytes)

    result = await search_documents_impl(
        "https://objects.test/index",
        "Recipe Alpha component concentration interfacial tension measurement method",
    )

    assert len(result.results) == 1
    assert "Recipe Alpha" in result.results[0].excerpt
