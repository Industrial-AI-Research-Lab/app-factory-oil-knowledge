from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from ..tool_result import log_outcome, tool_result
from .validate import validate_calculator_spec_impl


async def validate_calculator_spec(
    collection_url: str,
    expected_collection_sha256: str,
    ontology_url: str,
    expected_ontology_sha256: str,
    spec: dict[str, Any],
    upload_url: str,
) -> dict[str, Any]:
    result = await tool_result(
        validate_calculator_spec_impl(
            collection_url,
            expected_collection_sha256,
            ontology_url,
            expected_ontology_sha256,
            spec,
            upload_url,
        )
    )
    log_outcome(
        "CALCULATOR",
        result,
        "validated and uploaded",
        calculator_id=result.get("calculator_id"),
        samples=result.get("sample_count"),
        sha256=result.get("sha256"),
    )
    return result


def register_calculator_tools(mcp: FastMCP) -> None:
    mcp.tool(name="validate_calculator_spec")(validate_calculator_spec)
