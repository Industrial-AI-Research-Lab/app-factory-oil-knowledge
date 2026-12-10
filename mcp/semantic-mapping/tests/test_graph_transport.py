
import asyncio
import inspect
from threading import BoundedSemaphore

from semantic_mapping_adapter.graph_delivery_models import GraphToolError, GraphToolResponse
from semantic_mapping_mcp import graph_tool


class Registry:
    def tool(self, **options):
        self.options = options

        def register(fn):
            self.function = fn
            return fn

        return register


def test_transport_offloads_worker_and_preserves_structured_response(monkeypatch, project_graph):
    registry = Registry()
    observed = {}
    response = GraphToolResponse(
        status="error", error=GraphToolError(code="E_GRAPH_MAPPING_FAILED", stage="mapping", message="failed")
    )

    def worker(project, slots, load_settings):
        observed["project"] = project
        # Blocking worker must not be on an asyncio event loop thread.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            observed["worker"] = True
        return response

    monkeypatch.setattr(graph_tool, "deliver_project_graph", worker)
    function = graph_tool.register_graph_tool(registry, BoundedSemaphore(1), lambda: None)
    assert inspect.iscoroutinefunction(function)
    assert asyncio.run(function(project_graph)) is response
    assert observed == {"project": project_graph, "worker": True}


def test_discovery_includes_graph_tool_and_typed_response():
    from semantic_mapping_mcp.server import mcp

    tools = asyncio.run(mcp.list_tools())
    by_name = {tool.name: tool for tool in tools}
    assert set(by_name) == {"map_project_graph"}
    graph = by_name["map_project_graph"]
    assert graph.inputSchema["required"] == ["project"]
    assert graph.outputSchema["properties"]["schema_version"]["const"] == "semantic-graph-tool/v1"


