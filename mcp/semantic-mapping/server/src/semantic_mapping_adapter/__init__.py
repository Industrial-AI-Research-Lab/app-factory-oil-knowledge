"""Public API of the adapter: the single entry point for the MCP transport.

Settings come from :mod:`.config`, reference works from :mod:`.reference_catalog`, whole-project mapping from
:mod:`.graph` and :mod:`.graph_delivery`. Importing the package reads no environment and opens no connections.
"""

from .config import RuntimeSettings, load_runtime_settings
from .candidate_choice import CHOICE_INSTRUCTIONS, Pick, choose_candidate
from .graph_delivery import deliver_project_graph
from .graph_delivery_models import GraphArtifact, GraphToolError, GraphToolResponse
from .graph import ancestor_chain, build_planning_csv, map_project_graph, validate_project_graph
from .graph_models import (
    E_GRAPH_AMBIGUOUS,
    E_GRAPH_CYCLE,
    E_GRAPH_DUPLICATE_ID,
    E_GRAPH_EMPTY,
    E_GRAPH_HIERARCHY_INVALID,
    E_GRAPH_LIMIT_EXCEEDED,
    E_GRAPH_MAPPING_FAILED,
    E_GRAPH_SCHEMA_INVALID,
    E_GRAPH_UNKNOWN_HIERARCHY,
    E_GRAPH_UNKNOWN_PARENT,
    E_GRAPH_UNKNOWN_PREDECESSOR,
    E_GRAPH_UNMAPPED,
    GRAPH_MAX_EDGES_PER_WORK,
    GRAPH_MAX_NODES,
    GRAPH_MAX_TEXT_CHARS,
    GRAPH_MAX_WORKS,
    GRAPH_SCHEMA_VERSION,
    MAPPED_SCHEMA_VERSION,
    GraphDiagnostic,
    GraphEdge,
    GraphMappingRequest,
    HierarchyNodeInput,
    MappedGraphResult,
    MappedWorkEntry,
    WorkNodeInput,
)
from .reference_catalog import ReferenceCatalog, ReferenceWork, load_reference_catalog
from .typed_choice import ChoiceResult, JevChoice, TypedChoice, build_typed_chooser

__all__ = [
    "CHOICE_INSTRUCTIONS",
    "ChoiceResult",
    "E_GRAPH_AMBIGUOUS",
    "JevChoice",
    "Pick",
    "TypedChoice",
    "build_typed_chooser",
    "choose_candidate",
    "GraphArtifact",
    "GraphToolError",
    "GraphToolResponse",
    "deliver_project_graph",
    "E_GRAPH_CYCLE",
    "E_GRAPH_DUPLICATE_ID",
    "E_GRAPH_EMPTY",
    "E_GRAPH_HIERARCHY_INVALID",
    "E_GRAPH_LIMIT_EXCEEDED",
    "E_GRAPH_MAPPING_FAILED",
    "E_GRAPH_SCHEMA_INVALID",
    "E_GRAPH_UNKNOWN_HIERARCHY",
    "E_GRAPH_UNKNOWN_PARENT",
    "E_GRAPH_UNKNOWN_PREDECESSOR",
    "E_GRAPH_UNMAPPED",
    "GRAPH_MAX_EDGES_PER_WORK",
    "GRAPH_MAX_NODES",
    "GRAPH_MAX_TEXT_CHARS",
    "GRAPH_MAX_WORKS",
    "GRAPH_SCHEMA_VERSION",
    "MAPPED_SCHEMA_VERSION",
    "GraphDiagnostic",
    "GraphEdge",
    "GraphMappingRequest",
    "HierarchyNodeInput",
    "MappedGraphResult",
    "MappedWorkEntry",
    "ReferenceCatalog",
    "ReferenceWork",
    "RuntimeSettings",
    "load_reference_catalog",
    "WorkNodeInput",
    "ancestor_chain",
    "build_planning_csv",
    "load_runtime_settings",
    "map_project_graph",
    "validate_project_graph",
]
