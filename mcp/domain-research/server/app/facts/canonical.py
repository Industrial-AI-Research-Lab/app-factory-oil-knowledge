from __future__ import annotations

from ..fact_models import Fact
from ..json_codec import canonical_json_bytes
from ..ontology.models import OntologyDocument


def canonical_batch(
    facts: list[Fact],
    ontology: OntologyDocument,
    index_sha256: str,
    ontology_sha256: str,
) -> bytes:
    return canonical_json_bytes(
        {
            "schema_version": 1,
            "index_sha256": index_sha256,
            "ontology_sha256": ontology_sha256,
            "ontology_id": ontology.ontology_id,
            "ontology_version": ontology.version,
            "facts": sorted(
                (fact.model_dump(mode="json") for fact in facts),
                key=lambda item: (item["kind"], item["id"]),
            ),
        }
    )
