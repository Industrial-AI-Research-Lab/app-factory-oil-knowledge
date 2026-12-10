from __future__ import annotations

import hashlib

from ..artifact_cache import download_bytes
from ..config import Settings
from . import ReadOntologyResult
from .parse import parse_approved_ontology


async def read_ontology_impl(
    ontology_url: str,
    expected_ontology_sha256: str,
) -> ReadOntologyResult:
    payload = await download_bytes(
        ontology_url,
        max_bytes=Settings.from_env().max_download_bytes,
        expected_sha256=expected_ontology_sha256,
    )
    document = parse_approved_ontology(payload)
    return ReadOntologyResult(
        sha256=hashlib.sha256(payload).hexdigest(),
        ontology=document.model_dump(mode="json"),
    )
