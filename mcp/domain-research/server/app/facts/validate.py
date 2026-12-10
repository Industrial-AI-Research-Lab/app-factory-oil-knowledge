from __future__ import annotations

import asyncio
import hashlib

from ..artifact_cache import download_bytes, local_artifact
from ..config import Settings
from ..fact_models import parse_facts
from ..http_io import upload_bytes
from ..ontology import ValidateFactBatchResult
from ..ontology.parse import parse_approved_ontology
from .against_ontology import check_facts_against_ontology
from .canonical import canonical_batch
from .evidence import check_evidence, load_evidence_fragments


async def validate_fact_batch_impl(
    index_url: str,
    expected_index_sha256: str,
    ontology_url: str,
    expected_ontology_sha256: str,
    facts: object,
    upload_url: str,
) -> ValidateFactBatchResult:
    parsed_facts = parse_facts(facts)
    settings = Settings.from_env()
    async with local_artifact(
        index_url,
        max_bytes=settings.max_download_bytes,
        expected_sha256=expected_index_sha256,
    ) as index:
        ontology_bytes = await download_bytes(
            ontology_url,
            max_bytes=settings.max_download_bytes,
            expected_sha256=expected_ontology_sha256,
        )
        ontology = parse_approved_ontology(ontology_bytes)
        check_facts_against_ontology(parsed_facts, ontology)
        fragments = await asyncio.to_thread(
            load_evidence_fragments,
            index.path,
            parsed_facts,
        )
    check_evidence(parsed_facts, fragments)
    ontology_sha256 = hashlib.sha256(ontology_bytes).hexdigest()
    payload = canonical_batch(parsed_facts, ontology, index.sha256, ontology_sha256)
    upload = await upload_bytes(upload_url, payload, content_type="application/json")
    return ValidateFactBatchResult(
        schema_version=1,
        index_sha256=index.sha256,
        ontology_sha256=ontology_sha256,
        ontology_id=ontology.ontology_id,
        ontology_version=ontology.version,
        fact_count=len(parsed_facts),
        sha256=upload.sha256,
        size_bytes=upload.size_bytes,
    )
