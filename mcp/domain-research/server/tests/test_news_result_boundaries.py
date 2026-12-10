import json

import pytest
from app.errors import ToolFailure
from news_test_support import (
    NewsObjectTransport,
    approved_brief,
    bundle_bytes,
)


@pytest.mark.asyncio
async def test_finalize_rejects_non_utf8_source_bundle_with_stable_error():
    transport = NewsObjectTransport(b"\xff")

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize()

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_rejects_deeply_nested_source_bundle_with_stable_error():
    transport = NewsObjectTransport(b"[" * 2_000 + b"]" * 2_000)

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize()

    assert caught.value.code == "SOURCE_BUNDLE_INVALID"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_rejects_bundle_checksum_mismatch_before_upload():
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(expected_bundle_sha256="f" * 64)

    assert caught.value.code == "SOURCE_CHECKSUM_MISMATCH"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_proof",
    [
        {"expected_bundle_sha256": ""},
        {"bundle_receipt": ""},
    ],
)
async def test_finalize_rejects_empty_snapshot_proof(invalid_proof):
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(**invalid_proof)

    assert caught.value.code == "INPUT_INVALID"
    assert transport.requests == []


@pytest.mark.asyncio
async def test_finalize_rejects_snapshot_from_another_brief_query():
    bundle = json.loads(bundle_bytes())
    bundle["query"] = "unrelated approved query"
    transport = NewsObjectTransport(
        json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()
    )

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize()

    assert caught.value.code == "NEWS_BRIEF_MISMATCH"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_accepts_search_query_at_length_limit():
    query = "q" * 400
    brief = approved_brief()
    brief["query"] = query
    bundle = json.loads(bundle_bytes())
    bundle["query"] = query
    transport = NewsObjectTransport(
        json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()
    )

    async with transport.client:
        result = await transport.finalize(brief=brief)

    assert result.publication_count == 2


@pytest.mark.asyncio
async def test_finalize_rejects_search_query_above_length_limit():
    brief = approved_brief()
    brief["query"] = "q" * 401
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(brief=brief)

    assert caught.value.code == "NEWS_SCHEMA_INVALID"
    assert transport.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("correction_cycle", [False, True])
async def test_finalize_rejects_boolean_correction_cycle(correction_cycle):
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(
                critique={"correction_cycle": correction_cycle, "notes": []}
            )

    assert caught.value.code == "NEWS_SCHEMA_INVALID"
    assert transport.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("include_domains", "exclude_domains"),
    [
        (["example.test"], []),
        (["ource.test"], []),
        (["bad["], []),
        ([], ["test"]),
        (["test"], ["source.test"]),
    ],
)
async def test_finalize_rejects_included_source_outside_domain_filters(
    include_domains,
    exclude_domains,
):
    brief = approved_brief()
    brief["include_domains"] = include_domains
    brief["exclude_domains"] = exclude_domains
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(brief=brief)

    assert caught.value.code == "NEWS_BRIEF_MISMATCH"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_accepts_included_source_from_subdomain():
    brief = approved_brief()
    brief["include_domains"] = ["test"]
    transport = NewsObjectTransport()

    async with transport.client:
        result = await transport.finalize(brief=brief)

    assert result.publication_count == 2
