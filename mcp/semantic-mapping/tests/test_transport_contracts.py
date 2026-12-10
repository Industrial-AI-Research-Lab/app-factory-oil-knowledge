
import asyncio
import importlib
import json

import pytest
from pydantic import ValidationError

import semantic_mapping_adapter
import semantic_mapping_mcp.server as srv
from semantic_mapping_adapter.graph_delivery import deliver_project_graph

CATALOG = {
    "schema": "normative-catalog/v1", "catalog_id": "c", "version": "1",
    "works": [{"work_id": "N1", "unit": "m", "name": "Weld", "variants": []}],
}


@pytest.fixture
def environment(monkeypatch, tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(CATALOG), encoding="utf-8")
    monkeypatch.setenv("SEMANTIC_NORMATIVE_CATALOG", str(path))
    monkeypatch.setenv("TYPESAFE_API_KEY", "PRIVATE-KEY")
    return monkeypatch


def test_the_only_announced_tool_maps_a_project_graph():
    tools = {tool.name: tool for tool in asyncio.run(srv.mcp.list_tools())}
    assert set(tools) == {"map_project_graph"}
    assert tools["map_project_graph"].inputSchema["required"] == ["project"]


def test_importing_the_server_reads_no_settings(monkeypatch):
    """A service with a broken configuration still starts and answers."""

    def forbidden(*args, **kwargs):
        raise AssertionError("settings were loaded at import time")

    monkeypatch.setattr(semantic_mapping_adapter, "load_runtime_settings", forbidden)
    try:
        importlib.reload(srv)
    finally:
        monkeypatch.undo()
        importlib.reload(srv)


def test_the_entry_point_accepts_only_streamable_http(monkeypatch):
    seen: list = []
    monkeypatch.setattr(srv.mcp, "run", lambda transport=None, **kw: seen.append(transport))
    srv.main([])
    srv.main(["--transport", "streamable-http"])
    assert seen == ["streamable-http", "streamable-http"]
    with pytest.raises(SystemExit):
        srv.main(["--transport", "sse"])
    assert (srv.HOST, srv.PORT, srv.MCP_PATH) == ("0.0.0.0", 8080, "/mcp") and srv.mcp.name == "semantic-mapping"


@pytest.mark.parametrize("port,expected", [("bad", 8080), ("0", 8080), ("70000", 8080), ("9000", 9000)])
def test_port_env_parsing(monkeypatch, port, expected):
    monkeypatch.setenv("PORT", port)
    reloaded = importlib.reload(srv)
    try:
        assert reloaded.PORT == expected
    finally:
        monkeypatch.undo()
        importlib.reload(srv)


def test_a_complete_configuration_loads(environment):
    settings = srv.load_settings()
    assert settings.jev_model == "jev-1.13.0" and "PRIVATE-KEY" not in repr(settings)


@pytest.mark.parametrize(
    "name,value",
    [("TYPESAFE_API_KEY", ""), ("TYPESAFE_API_KEY", None), ("SEMANTIC_NORMATIVE_CATALOG", ""),
     ("SEMANTIC_NORMATIVE_CATALOG", None), ("SEMANTIC_NORMATIVE_CATALOG", "/private/missing.json"),
     ("TYPESAFE_BASE_URL", "https://user:PRIVATE@jev.test"), ("TYPESAFE_BASE_URL", "ftp://jev.test"),
     ("JEV_OPTIONS_PER_CALL", "1"), ("JEV_MIN_CONFIDENCE", "1.1")],
)
def test_a_broken_configuration_is_one_redacted_answer(environment, project_graph, name, value):
    environment.delenv(name, raising=False)
    if value is not None:
        environment.setenv(name, value)
    with pytest.raises((ValidationError, ValueError)):
        srv.load_settings()
    response = deliver_project_graph(project_graph, srv.request_slots, srv.load_settings)
    assert (response.error.code, response.error.stage, response.error.retryable) == (
        "E_GRAPH_CONFIG_INVALID", "configuration", False,
    )
    assert "PRIVATE" not in response.model_dump_json() and "private" not in response.model_dump_json()
