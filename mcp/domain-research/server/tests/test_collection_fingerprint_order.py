import pytest

from app.collection.build import build_collection_impl
from app.collection.query import inspect_collection_impl
from app.facts import validate_fact_batch_impl
from app.ontology.validation import validate_ontology_impl
from knowledge_test_support import (
    indexed_fragment,
    ontology_fixture,
    sha256,
    valid_facts,
)


@pytest.mark.asyncio
async def test_build_and_inspect_share_sorted_batch_checksums(httpx_mock):
    index_bytes, fragment_id, fragment_text = await indexed_fragment(httpx_mock)
    ontology_url = "https://objects.test/ontology"
    httpx_mock.add_response(method="PUT", url=ontology_url)
    await validate_ontology_impl(ontology_fixture(), ontology_url)
    ontology_bytes = httpx_mock.get_request(method="PUT", url=ontology_url).content
    index_url = "https://objects.test/index"
    for url, payload in ((index_url, index_bytes), (ontology_url, ontology_bytes)):
        httpx_mock.add_response(
            method="GET", url=url, content=payload, is_reusable=True
        )

    facts = valid_facts(fragment_id, fragment_text)
    batches = []
    for index, batch_facts in enumerate((facts[:2], facts[2:])):
        url = f"https://objects.test/batch-{index}"
        httpx_mock.add_response(method="PUT", url=url)
        result = await validate_fact_batch_impl(
            index_url,
            sha256(index_bytes),
            ontology_url,
            sha256(ontology_bytes),
            batch_facts,
            url,
        )
        payload = httpx_mock.get_request(method="PUT", url=url).content
        httpx_mock.add_response(method="GET", url=url, content=payload)
        batches.append({"url": url, "expected_sha256": result.sha256})
    batches.sort(key=lambda batch: batch["expected_sha256"], reverse=True)

    collection_url = "https://objects.test/collection"
    httpx_mock.add_response(method="PUT", url=collection_url)
    built = await build_collection_impl(
        index_url,
        sha256(index_bytes),
        ontology_url,
        sha256(ontology_bytes),
        batches,
        collection_url,
    )
    collection_bytes = httpx_mock.get_request(method="PUT", url=collection_url).content
    httpx_mock.add_response(method="GET", url=collection_url, content=collection_bytes)
    inspected = await inspect_collection_impl(collection_url, built.sha256)

    assert (
        built.fact_batch_sha256s
        == inspected.input_checksums["fact_batch_sha256s"]
        == sorted(batch["expected_sha256"] for batch in batches)
    )
