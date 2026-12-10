from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ValidateCalculatorSpecResult:
    schema_version: int
    calculator_id: str
    ontology_sha256: str
    collection_sha256: str
    row_counts: dict[str, int]
    sample_count: int
    sha256: str
    size_bytes: int
