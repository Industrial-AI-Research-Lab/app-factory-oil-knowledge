"""Every error code an agent can meet is in the tool description, and the agent bundle names only real codes.

The tests import the service constants (no regex over the sources), so a code missing from the description or no
longer existing fails here.
"""

import asyncio
import json
import re
from pathlib import Path

import semantic_mapping_adapter.graph_delivery_models as delivery
import semantic_mapping_adapter.graph_models as models
import semantic_mapping_mcp.server as srv
from semantic_mapping_adapter.graph_delivery_models import GRAPH_DIAGNOSTIC_CODES, GRAPH_INPUT_CODES, GRAPH_SERVICE_CODES

BUNDLE = Path(__file__).resolve().parents[3] / "examples" / "configurations" / "oil-gas" / "oil-gas-mcp-bundle.json"
CODE = re.compile(r"\bE_GRAPH_[A-Z_]+\b")
# Raised inside the mapping layer, never answered: the tool answers status=error with the safe E_GRAPH_MAPPING_FAILED.
INTERNAL = {"E_GRAPH_CHOICE_FAILED"}


def defined_codes() -> set[str]:
    return {
        value
        for module in (models, delivery)
        for name, value in vars(module).items()
        if name.startswith("E_GRAPH_") and isinstance(value, str)
    }


def description() -> str:
    tools = {tool.name: tool for tool in asyncio.run(srv.mcp.list_tools())}
    return tools["map_project_graph"].description


def test_the_three_code_sets_are_exactly_the_codes_the_service_defines():
    listed = [*GRAPH_INPUT_CODES, *GRAPH_SERVICE_CODES, *GRAPH_DIAGNOSTIC_CODES]
    assert len(listed) == len(set(listed)), "a code is in two sets"
    assert set(listed) == defined_codes() - INTERNAL


def test_the_tool_description_names_every_code_of_the_three_sets():
    text = description()
    missing = [code for code in (*GRAPH_INPUT_CODES, *GRAPH_SERVICE_CODES, *GRAPH_DIAGNOSTIC_CODES) if code not in text]
    assert missing == [], f"not in the description of map_project_graph: {missing}"
    assert not (set(CODE.findall(text)) & INTERNAL), "an internal code never reaches the agent"


def test_the_description_tells_which_failures_may_be_retried():
    text = description()
    assert "never retried" in text and "retryable" in text


def test_diagnostics_are_the_codes_the_mapping_emits_for_a_work():
    assert set(GRAPH_DIAGNOSTIC_CODES) == {"E_GRAPH_UNMAPPED", "E_GRAPH_AMBIGUOUS"}


def test_the_bundle_names_only_codes_that_exist_and_none_that_stay_internal():
    prompt = json.loads(BUNDLE.read_text(encoding="utf-8"))["items"]["agents"][0]["system_prompt"]
    named = set(CODE.findall(prompt))
    assert named - defined_codes() == set(), "named in the bundle, not defined in the service"
    assert named & INTERNAL == set()


def test_the_bundle_points_the_agent_to_the_tool_descriptions_instead_of_copying_the_lists():
    prompt = json.loads(BUNDLE.read_text(encoding="utf-8"))["items"]["agents"][0]["system_prompt"]
    assert "descriptions of map_project_graph and schedule_project" in prompt
    assert len(set(CODE.findall(prompt))) <= 3, "the full code lists live in the tool descriptions, not in the prompt"
