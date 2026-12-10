from __future__ import annotations

import json

import pytest
from app.collection.build import build_collection_impl
from app.collection.merge import merge_facts, parse_entity_merge
from app.collection.query import inspect_collection_impl
from app.errors import ToolFailure
from app.fact_models import parse_facts
from collection_merge_test_support import (
    TABLE_DUMPS,
    build_from,
    entity_fact,
    merge_artifacts,
    relation_fact,
    table_rows,
    unvalidated_batch,
    validated_batch,
)
from knowledge_test_support import sha256


def test_parse_entity_merge_defaults_to_strict_and_rejects_unknown():
    assert parse_entity_merge(None) == "strict"
    assert parse_entity_merge("strict") == "strict"
    assert parse_entity_merge("merge_identical") == "merge_identical"
    for bad in ("", "MERGE_IDENTICAL", "merge", 1, ["strict"]):
        with pytest.raises(ToolFailure, match="INPUT_INVALID"):
            parse_entity_merge(bad)


@pytest.mark.asyncio
async def test_strict_default_matches_explicit_strict_rows_and_fingerprint(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    batch = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"}),
        entity_fact(fragment_id, "component:a", "component", {"component.name": "Component A"}, "Component A"),
        relation_fact(fragment_id, "relation:a", "component:a"),
    ])
    default, default_bytes = await build_from(httpx_mock, index_bytes, ontology_bytes, [batch], "https://objects.test/c1")
    explicit, explicit_bytes = await build_from(
        httpx_mock, index_bytes, ontology_bytes, [batch], "https://objects.test/c2", entity_merge="strict"
    )
    assert default.counts == explicit.counts == {"nodes": 2, "relations": 1, "observations": 0, "fragments": 1, "source_status": 1}
    assert default.input_fingerprint == explicit.input_fingerprint
    for sql in TABLE_DUMPS:
        assert table_rows(default_bytes, sql) == table_rows(explicit_bytes, sql), sql
    assert table_rows(
        default_bytes,
        "SELECT key FROM metadata WHERE key IN ('entity_merge','merged_entity_count','entity_property_conflicts')",
    ) == []


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_strict_still_rejects_same_entity_in_two_batches(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    shared = entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"})
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [shared], "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [shared], "https://objects.test/u2")
    with pytest.raises(ToolFailure, match="FACT_ID_DUPLICATE"):
        await build_from(httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c")


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_strict_validates_batches_in_listed_order(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    unknown_fragment = unvalidated_batch(index_bytes, ontology_bytes, [
        entity_fact("0" * 64, "recipe:a", "recipe", {"recipe.name": "A"})
    ])
    absent_quote = unvalidated_batch(index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:b", "recipe", {"recipe.name": "B"}, "absent quote")
    ])
    for listed, code in (
        ([unknown_fragment, absent_quote], "FACT_SOURCE_INVALID"),
        ([absent_quote, unknown_fragment], "FACT_EVIDENCE_INVALID"),
    ):
        with pytest.raises(ToolFailure) as info:
            await build_from(httpx_mock, index_bytes, ontology_bytes, listed, "https://objects.test/c")
        assert info.value.code == code


@pytest.mark.asyncio
async def test_merge_identical_unions_properties_and_counts_node_once(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"}),
        entity_fact(fragment_id, "component:a", "component", {"component.name": "Component A"}, "Component A"),
        relation_fact(fragment_id, "relation:a", "component:a"),
    ], "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A", "recipe.family": "AOS"}),
        entity_fact(fragment_id, "component:b", "component", {"component.name": "Component B"}, "Component B"),
        relation_fact(fragment_id, "relation:b", "component:b"),
    ], "https://objects.test/u2")
    result, collection_bytes = await build_from(
        httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c", entity_merge="merge_identical"
    )
    assert result.counts["nodes"] == 3
    assert result.counts["relations"] == 2
    assert result.counts["merged_entities"] == 1
    assert result.counts["property_conflicts"] == 0
    assert table_rows(collection_bytes, "SELECT properties_json FROM nodes WHERE node_id='recipe:sample-a'") == [
        ('{"recipe.family":"AOS","recipe.name":"Sample A"}',)
    ]
    assert table_rows(collection_bytes, "SELECT value_json FROM metadata WHERE key='entity_merge'") == [('"merge_identical"',)]
    assert table_rows(collection_bytes, "SELECT value_json FROM metadata WHERE key='merged_entity_count'") == [("1",)]
    assert table_rows(collection_bytes, "SELECT value_json FROM metadata WHERE key='entity_property_conflicts'") == [("[]",)]


@pytest.mark.asyncio
async def test_merge_identical_keeps_smallest_sha_value_and_records_conflict(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"})
    ], "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample B"})
    ], "https://objects.test/u2")
    (kept_sha, kept_name), (dropped_sha, _) = sorted(
        [(sha256(one), "Sample A"), (sha256(two), "Sample B")]
    )
    result, collection_bytes = await build_from(
        httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c", entity_merge="merge_identical"
    )
    assert result.counts["merged_entities"] == 1
    assert result.counts["property_conflicts"] == 1
    [(properties,)] = table_rows(collection_bytes, "SELECT properties_json FROM nodes WHERE node_id='recipe:sample-a'")
    assert json.loads(properties) == {"recipe.name": kept_name}
    [(conflicts,)] = table_rows(collection_bytes, "SELECT value_json FROM metadata WHERE key='entity_property_conflicts'")
    assert json.loads(conflicts) == [{
        "node_id": "recipe:sample-a",
        "property": "recipe.name",
        "kept_batch_sha256": kept_sha,
        "dropped_batch_sha256": dropped_sha,
    }]


@pytest.mark.asyncio
async def test_inspect_counts_match_build_counts_under_merge_identical(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"})
    ], "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample B"})
    ], "https://objects.test/u2")
    built, collection_bytes = await build_from(
        httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c", entity_merge="merge_identical"
    )
    httpx_mock.add_response(url="https://objects.test/collection", content=collection_bytes)
    inspected = await inspect_collection_impl("https://objects.test/collection", built.sha256)
    assert inspected.counts == built.counts


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_merge_identical_keeps_type_mismatch_as_duplicate(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "shared:x", "recipe", {"recipe.name": "Sample A"})
    ], "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, [
        entity_fact(fragment_id, "shared:x", "component", {"component.name": "Component A"}, "Component A")
    ], "https://objects.test/u2")
    with pytest.raises(ToolFailure, match="FACT_ID_DUPLICATE"):
        await build_from(
            httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c", entity_merge="merge_identical"
        )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_merge_identical_still_rejects_duplicate_relation_ids(httpx_mock):
    index_bytes, ontology_bytes, fragment_id = await merge_artifacts(httpx_mock)
    facts = [
        entity_fact(fragment_id, "recipe:sample-a", "recipe", {"recipe.name": "Sample A"}),
        entity_fact(fragment_id, "component:a", "component", {"component.name": "Component A"}, "Component A"),
        relation_fact(fragment_id, "relation:a", "component:a"),
    ]
    one = await validated_batch(httpx_mock, index_bytes, ontology_bytes, facts, "https://objects.test/u1")
    two = await validated_batch(httpx_mock, index_bytes, ontology_bytes, facts, "https://objects.test/u2")
    with pytest.raises(ToolFailure, match="FACT_ID_DUPLICATE"):
        await build_from(
            httpx_mock, index_bytes, ontology_bytes, [one, two], "https://objects.test/c", entity_merge="merge_identical"
        )


def test_merge_identical_picks_evidence_by_sorted_batch_sha():
    fragment_a, fragment_b = "a" * 64, "b" * 64
    first = parse_facts([entity_fact(fragment_a, "recipe:x", "recipe", {"recipe.name": "X"}, "X")])
    second = parse_facts([entity_fact(fragment_b, "recipe:x", "recipe", {"recipe.name": "X"}, "X")])
    outcome = merge_facts([("ff" * 32, first), ("00" * 32, second)], "merge_identical")
    assert outcome.merged_entities == 1
    assert [f.id for f in outcome.facts] == ["recipe:x"]
    assert outcome.facts[0].evidence.fragment_id == fragment_b
    reversed_outcome = merge_facts([("00" * 32, second), ("ff" * 32, first)], "merge_identical")
    assert reversed_outcome.facts[0].evidence.fragment_id == fragment_b


def test_merge_identical_folds_three_batches_keeping_each_property_from_its_smallest_sha():
    def declared(properties):
        return parse_facts([entity_fact("a" * 64, "recipe:x", "recipe", properties, "X")])

    outcome = merge_facts([
        ("22" * 32, declared({"recipe.name": "Z", "recipe.family": "F2"})),
        ("00" * 32, declared({"recipe.name": "X"})),
        ("11" * 32, declared({"recipe.name": "Y", "recipe.family": "F1"})),
    ], "merge_identical")
    assert outcome.merged_entities == 2
    assert outcome.facts[0].properties == {"recipe.name": "X", "recipe.family": "F1"}
    assert outcome.property_conflicts == [
        {"node_id": "recipe:x", "property": "recipe.family", "kept_batch_sha256": "11" * 32, "dropped_batch_sha256": "22" * 32},
        {"node_id": "recipe:x", "property": "recipe.name", "kept_batch_sha256": "00" * 32, "dropped_batch_sha256": "11" * 32},
        {"node_id": "recipe:x", "property": "recipe.name", "kept_batch_sha256": "00" * 32, "dropped_batch_sha256": "22" * 32},
    ]


def test_merge_identical_keeps_stored_form_of_equal_value():
    first = parse_facts([entity_fact("a" * 64, "recipe:x", "recipe", {"recipe.ph": 7}, "X")])
    second = parse_facts([entity_fact("a" * 64, "recipe:x", "recipe", {"recipe.ph": 7.0}, "X")])
    outcome = merge_facts([("11" * 32, second), ("00" * 32, first)], "merge_identical")
    assert type(outcome.facts[0].properties["recipe.ph"]) is int
    assert outcome.property_conflicts == []


@pytest.mark.asyncio
async def test_unknown_policy_is_rejected_before_any_download(httpx_mock):
    with pytest.raises(ToolFailure, match="INPUT_INVALID"):
        await build_collection_impl(
            "https://objects.test/index", "a" * 64, "https://objects.test/ontology", "b" * 64,
            [{"url": "https://objects.test/batch", "expected_sha256": "c" * 64}],
            "https://objects.test/c", entity_merge="merge",
        )
    assert httpx_mock.get_requests() == []
