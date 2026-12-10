from __future__ import annotations

from typing import Annotated, Any

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .calculators.tools import register_calculator_tools
from .collection.build import FactBatchReference, build_collection_impl
from .collection.merge import STRICT
from .collection.query import inspect_collection_impl, query_collection_impl
from .documents.index import index_documents_impl
from .documents.search import (
    read_document_fragments_impl,
    search_documents_impl,
)
from .fact_models import FactInput
from .facts import validate_fact_batch_impl
from .ontology.read import read_ontology_impl
from .ontology.validation import validate_ontology_impl
from .startup import run
from .tool_result import log_outcome, tool_result
from .web_broad_tools import register_web_broad_tools

mcp = FastMCP(name="Domain Research MCP")
READ_ONLY = ToolAnnotations(readOnlyHint=True)
register_web_broad_tools(mcp)
register_calculator_tools(mcp)


@mcp.tool(name="index_documents")
async def index_documents(
    documents: list[dict[str, Any]],
    upload_url: str,
) -> dict[str, Any]:
    return await tool_result(index_documents_impl(documents, upload_url))


@mcp.tool(name="search_documents", annotations=READ_ONLY)
async def search_documents(
    index_url: str,
    query: str,
    expected_index_sha256: str,
    source_ids: list[str] | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    return await tool_result(
        search_documents_impl(
            index_url,
            query,
            source_ids,
            limit,
            expected_index_sha256=expected_index_sha256,
        )
    )


@mcp.tool(name="read_document_fragments", annotations=READ_ONLY)
async def read_document_fragments(
    index_url: str,
    fragment_ids: list[str],
    expected_index_sha256: str,
    max_chars_per_fragment: int = 8_000,
) -> dict[str, Any]:
    return await tool_result(
        read_document_fragments_impl(
            index_url,
            fragment_ids,
            max_chars_per_fragment,
            expected_index_sha256=expected_index_sha256,
        )
    )


@mcp.tool(name="validate_ontology")
async def validate_ontology(
    ontology: Any,
    upload_url: str,
    expected_base_version: str | None = None,
) -> dict[str, Any]:
    result = await tool_result(
        validate_ontology_impl(ontology, upload_url, expected_base_version)
    )
    log_outcome(
        "ONTOLOGY",
        result,
        "validated and uploaded",
        ontology_id=result.get("ontology_id"),
        version=result.get("version"),
        sha256=result.get("sha256"),
    )
    return result


@mcp.tool(name="read_ontology", annotations=READ_ONLY)
async def read_ontology(
    ontology_url: str,
    expected_ontology_sha256: str,
) -> dict[str, Any]:
    result = await tool_result(
        read_ontology_impl(ontology_url, expected_ontology_sha256)
    )
    log_outcome(
        "ONTOLOGY", result, "verified", operation="read", sha256=result.get("sha256")
    )
    return result


@mcp.tool(name="validate_fact_batch")
async def validate_fact_batch(
    index_url: str,
    expected_index_sha256: str,
    ontology_url: str,
    expected_ontology_sha256: str,
    facts: FactInput | None,
    upload_url: str,
) -> dict[str, Any]:
    result = await tool_result(
        validate_fact_batch_impl(
            index_url,
            expected_index_sha256,
            ontology_url,
            expected_ontology_sha256,
            facts,
            upload_url,
        )
    )
    log_outcome(
        "FACT_BATCH",
        result,
        "validated and uploaded",
        facts=result.get("fact_count"),
        ontology_id=result.get("ontology_id"),
        sha256=result.get("sha256"),
    )
    return result


@mcp.tool(name="build_collection")
async def build_collection(
    index_url: str,
    expected_index_sha256: str,
    ontology_url: str,
    expected_ontology_sha256: str,
    fact_batches: list[FactBatchReference],
    upload_url: Annotated[
        str,
        Field(
            description=(
                "Presigned PUT URL for a .sqlite3 collection file, signed with "
                "Content-Type application/x-sqlite3."
            )
        ),
    ],
    entity_merge: Annotated[
        str | None,
        Field(
            description=(
                "Optional. 'strict' (default) keeps every fact ID unique across batches. "
                "'merge_identical' folds entity facts that share node_id and type_id into one node "
                "and unions their properties; a property with differing values keeps the value from "
                "the batch with the smallest SHA-256 and is listed in metadata entity_property_conflicts."
            )
        ),
    ] = None,
) -> dict[str, Any]:
    result = await tool_result(
        build_collection_impl(
            index_url,
            expected_index_sha256,
            ontology_url,
            expected_ontology_sha256,
            fact_batches,
            upload_url,
            entity_merge,
        )
    )
    counts = result.get("counts") or {}
    log_outcome(
        "COLLECTION",
        result,
        "uploaded",
        operation="build",
        nodes=counts.get("nodes"),
        relations=counts.get("relations"),
        observations=counts.get("observations"),
        entity_merge=entity_merge or STRICT,
        merged_entities=counts.get("merged_entities", 0),
        property_conflicts=counts.get("property_conflicts", 0),
        sha256=result.get("sha256"),
    )
    return result


@mcp.tool(name="inspect_collection", annotations=READ_ONLY)
async def inspect_collection(
    collection_url: str, expected_collection_sha256: str | None = None
) -> dict[str, Any]:
    result = await tool_result(
        inspect_collection_impl(collection_url, expected_collection_sha256)
    )
    log_outcome("COLLECTION", result, operation="inspect")
    return result


@mcp.tool(name="query_collection")
async def query_collection(
    collection_url: str,
    sql: str,
    parameters: list[str | int | float | None] | None = None,
    max_rows: int = 200,
    result_upload_url: str | None = None,
    expected_collection_sha256: str | None = None,
) -> dict[str, Any]:
    result = await tool_result(
        query_collection_impl(
            collection_url,
            sql,
            parameters,
            max_rows,
            result_upload_url,
            expected_collection_sha256,
        )
    )
    log_outcome(
        "COLLECTION",
        result,
        "completed",
        operation="query",
        rows=len(result.get("rows") or []),
        truncated=result.get("truncated"),
    )
    return result


def main() -> None:
    run(mcp)


if __name__ == "__main__":
    main()
