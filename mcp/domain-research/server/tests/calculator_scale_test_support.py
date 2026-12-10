from __future__ import annotations

import copy
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from calculator_test_support import _entity, _observation
from knowledge_test_support import ontology_fixture


def bulk_facts_fixture(fragment_id: str, count: int = 3000) -> list[dict[str, Any]]:
    facts = [_entity(fragment_id, "recipe:a", "Sample A")]
    facts.extend(
        _observation(
            fragment_id,
            f"observation:bulk-{index:05d}",
            "recipe:a",
            10.0 + (index % 5) * 0.1,
            "mN/m",
            {"interfacial_tension.temperature_c": 75},
            "Sample A shows",
        )
        for index in range(count)
    )
    return facts


def ontology_with_optional_unit() -> dict[str, Any]:
    ontology = copy.deepcopy(ontology_fixture())
    ontology["observation_types"][0]["unit_required"] = False
    return ontology


def mutate_unit(
    collection_bytes: bytes, observation_id: str, unit: str | None
) -> bytes:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "collection.sqlite3"
        path.write_bytes(collection_bytes)
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "UPDATE observations SET unit = ? WHERE observation_id = ?",
                (unit, observation_id),
            )
            connection.commit()
        finally:
            connection.close()
        return path.read_bytes()
