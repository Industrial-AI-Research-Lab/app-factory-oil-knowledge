from __future__ import annotations

from typing import NamedTuple

from ..errors import ToolFailure
from ..fact_models import EntityFact, Fact, ObservationFact, RelationFact

STRICT = "strict"
MERGE_IDENTICAL = "merge_identical"
POLICIES = (STRICT, MERGE_IDENTICAL)


def parse_entity_merge(value: object) -> str:
    if value is None:
        return STRICT
    if isinstance(value, str) and value in POLICIES:
        return value
    raise ToolFailure(
        "INPUT_INVALID", f"entity_merge must be one of {', '.join(POLICIES)}"
    )


class MergeOutcome(NamedTuple):
    facts: list[Fact]
    merged_entities: int
    property_conflicts: list[dict[str, str]]


def merge_facts(batches: list[tuple[str, list[Fact]]], policy: str) -> MergeOutcome:
    if policy == STRICT:
        listed = [fact for _, facts in batches for fact in facts]
        _require_unique_ids(listed)
        _validate_endpoints(listed)
        return MergeOutcome(listed, 0, [])
    entities: dict[str, EntityFact] = {}
    kept_from: dict[tuple[str, str], str] = {}
    others: list[Fact] = []
    conflicts: list[dict[str, str]] = []
    folded = 0
    # Fold in sorted-SHA order so the kept evidence does not depend on how the agent listed the batches.
    for batch_sha256, facts in sorted(batches, key=lambda item: item[0]):
        for fact in facts:
            if not isinstance(fact, EntityFact):
                others.append(fact)
                continue
            kept = entities.get(fact.id)
            if kept is not None and kept.type_id != fact.type_id:
                raise ToolFailure(
                    "FACT_ID_DUPLICATE", "Fact IDs must be unique across batches"
                )
            properties = {} if kept is None else dict(kept.properties)
            for key, value in fact.properties.items():
                origin = kept_from.setdefault((fact.id, key), batch_sha256)
                if key not in properties:
                    properties[key] = value
                elif properties[key] != value:
                    conflicts.append(
                        {
                            "node_id": fact.id,
                            "property": key,
                            "kept_batch_sha256": origin,
                            "dropped_batch_sha256": batch_sha256,
                        }
                    )
            if kept is None:
                entities[fact.id] = fact
            else:
                entities[fact.id] = kept.model_copy(update={"properties": properties})
                folded += 1
    merged = [*entities.values(), *others]
    _require_unique_ids(merged)
    _validate_endpoints(merged)
    conflicts.sort(
        key=lambda item: (
            item["node_id"],
            item["property"],
            item["dropped_batch_sha256"],
        )
    )
    return MergeOutcome(merged, folded, conflicts)


def _require_unique_ids(facts: list[Fact]) -> None:
    ids = [fact.id for fact in facts]
    if len(ids) != len(set(ids)):
        raise ToolFailure("FACT_ID_DUPLICATE", "Fact IDs must be unique across batches")


def _validate_endpoints(facts: list[Fact]) -> None:
    entities = {fact.id: fact.type_id for fact in facts if isinstance(fact, EntityFact)}
    for fact in facts:
        if isinstance(fact, RelationFact):
            if (
                entities.get(fact.source_entity_id) != fact.source_type_id
                or entities.get(fact.target_entity_id) != fact.target_type_id
            ):
                raise ToolFailure(
                    "FACT_ENDPOINT_INVALID", "Relation endpoints are invalid"
                )
        elif isinstance(fact, ObservationFact) and (
            entities.get(fact.subject_entity_id) != fact.subject_type_id
        ):
            raise ToolFailure("FACT_ENDPOINT_INVALID", "Observation subject is invalid")
