"""Facts against the approved ontology. Every rejection names the fact: the
extractor fixes one fact and resubmits instead of guessing across a batch."""

from __future__ import annotations

import math
import unicodedata
from typing import Any

from ..errors import ToolFailure
from ..fact_models import EntityFact, Fact, ObservationFact, RelationFact
from ..ontology.models import OntologyDocument


def check_facts_against_ontology(facts: list[Fact], ontology: OntologyDocument) -> None:
    entities = {item.id: item for item in ontology.entity_types}
    relations = {item.id: item for item in ontology.relation_types}
    observations = {item.id: item for item in ontology.observation_types}
    batch_entities = {
        fact.id: fact.type_id for fact in facts if isinstance(fact, EntityFact)
    }
    for fact in facts:
        if isinstance(fact, EntityFact):
            definition = _declared(entities, fact, "Entity type")
            _check_entity_properties(fact, definition.properties)
        elif isinstance(fact, RelationFact):
            definition = _declared(relations, fact, "Relation type")
            if (
                fact.source_type_id != definition.source_type
                or fact.target_type_id != definition.target_type
                or batch_entities.get(fact.source_entity_id, fact.source_type_id)
                != fact.source_type_id
                or batch_entities.get(fact.target_entity_id, fact.target_type_id)
                != fact.target_type_id
            ):
                raise ToolFailure(
                    "FACT_ENDPOINT_INVALID",
                    f"Relation {fact.id!r}: source_type_id/target_type_id must equal the "
                    f"declared {definition.source_type!r} -> {definition.target_type!r} "
                    "and the types of the entities named in the batch",
                )
        else:
            definition = _declared(observations, fact, "Observation type")
            if (
                fact.subject_type_id != definition.subject_type
                or batch_entities.get(fact.subject_entity_id, fact.subject_type_id)
                != fact.subject_type_id
            ):
                raise ToolFailure(
                    "FACT_ENDPOINT_INVALID",
                    f"Observation {fact.id!r}: subject_type_id must equal the declared "
                    f"{definition.subject_type!r} and the type of the subject entity",
                )
            _check_observation(fact, definition)


def _declared(definitions: dict[str, Any], fact: Fact, kind: str) -> Any:
    definition = definitions.get(fact.type_id)
    if definition is None:
        raise ToolFailure(
            "FACT_TYPE_UNKNOWN",
            f"{kind} {fact.type_id!r} of fact {fact.id!r} is not declared in the ontology",
        )
    return definition


def _check_entity_properties(fact: EntityFact, definitions: list[Any]) -> None:
    declared = {item.id: item for item in definitions}
    for key in fact.properties:
        if not _canonical_id(key) or key not in declared:
            raise ToolFailure(
                "FACT_TYPE_UNKNOWN",
                f"Property {key!r} of fact {fact.id!r} is not declared for type "
                f"{fact.type_id!r}",
            )
    for item in definitions:
        if item.required and item.id not in fact.properties:
            raise ToolFailure(
                "FACT_SCHEMA_INVALID",
                f"Required property {item.id!r} of fact {fact.id!r} is missing",
            )
    for key, value in fact.properties.items():
        if not _matches_value(value, declared[key].value_type):
            raise ToolFailure(
                "FACT_SCHEMA_INVALID",
                f"Property {key!r} of fact {fact.id!r} must be a "
                f"{declared[key].value_type}",
            )


def _check_observation(fact: ObservationFact, definition: Any) -> None:
    conditions = {item.id: item for item in definition.condition_properties}
    if not _matches_value(fact.value, definition.value_type):
        raise ToolFailure(
            "FACT_MEASUREMENT_INVALID",
            f"Observation {fact.id!r}: value must be a {definition.value_type}",
        )
    if definition.unit_required and fact.unit is None:
        raise ToolFailure(
            "FACT_MEASUREMENT_INVALID",
            f"Observation {fact.id!r}: unit is required for type {fact.type_id!r}",
        )
    for key in fact.conditions:
        if not _canonical_id(key) or key not in conditions:
            raise ToolFailure(
                "FACT_TYPE_UNKNOWN",
                f"Condition {key!r} of observation {fact.id!r} is not declared for "
                f"type {fact.type_id!r}",
            )
    for key, value in fact.conditions.items():
        if not _matches_value(value, conditions[key].value_type):
            raise ToolFailure(
                "FACT_MEASUREMENT_INVALID",
                f"Observation {fact.id!r}: condition {key!r} must be a "
                f"{conditions[key].value_type}",
            )
    for item in conditions.values():
        if item.required and item.id not in fact.conditions:
            raise ToolFailure(
                "FACT_MEASUREMENT_INVALID",
                f"Observation {fact.id!r}: required condition {item.id!r} is missing",
            )


def _matches_value(value: object, value_type: str) -> bool:
    if value_type == "string":
        return isinstance(value, str)
    if value_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return isinstance(value, int) or math.isfinite(value)
    if value_type == "boolean":
        return isinstance(value, bool)
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _canonical_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and "\x00" not in value
        and value == unicodedata.normalize("NFC", value)
    )
