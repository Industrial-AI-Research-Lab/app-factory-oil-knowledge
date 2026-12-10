from __future__ import annotations

from pydantic import ValidationError

from ..errors import ToolFailure
from ..json_codec import strict_json_loads
from .models import OntologyDocument
from .validation import check_references, check_unique_ids


def parse_approved_ontology(payload: bytes) -> OntologyDocument:
    """The ontology behind approved bytes; the same checks that validated it
    run again, so a hand-edited object never reaches the fact tools."""
    try:
        ontology = OntologyDocument.model_validate(
            strict_json_loads(payload.decode("utf-8"))
        )
        check_unique_ids(ontology)
        check_references(ontology)
        return ontology
    except ToolFailure:
        raise
    except (UnicodeDecodeError, ValueError, TypeError, RecursionError, ValidationError):
        raise ToolFailure(
            "ONTOLOGY_SCHEMA_INVALID",
            "Approved ontology does not match schema version 1",
        ) from None
