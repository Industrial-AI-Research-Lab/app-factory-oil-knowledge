"""Graph mapping contracts.

Typed `project-graph/v1` input and `mapped-project-graph/v1` output for
mapping the works of a whole project (hierarchy + works + dependencies) to the
works of a normative catalog.

Pure contracts: no environment reads, no I/O, no model calls. Validation that
needs no model lives in :mod:`.graph`; transport registration lives in
:mod:`semantic_mapping_mcp.graph_tool`.
"""

import math
from typing import Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from typing_extensions import TypedDict

__all__ = [
    "GRAPH_SCHEMA_VERSION",
    "MAPPED_SCHEMA_VERSION",
    "GRAPH_MAX_WORKS",
    "GRAPH_MAX_NODES",
    "GRAPH_MAX_EDGES_PER_WORK",
    "GRAPH_MAX_TEXT_CHARS",
    "PLANNING_CELL_LIMIT",
    "E_GRAPH_SCHEMA_INVALID",
    "E_GRAPH_EMPTY",
    "E_GRAPH_LIMIT_EXCEEDED",
    "E_GRAPH_DUPLICATE_ID",
    "E_GRAPH_UNKNOWN_PARENT",
    "E_GRAPH_UNKNOWN_HIERARCHY",
    "E_GRAPH_UNKNOWN_PREDECESSOR",
    "E_GRAPH_HIERARCHY_INVALID",
    "E_GRAPH_CYCLE",
    "E_GRAPH_UNMAPPED",
    "E_GRAPH_AMBIGUOUS",
    "E_GRAPH_MAPPING_FAILED",
    "GraphEdge",
    "HierarchyNodeInput",
    "WorkNodeInput",
    "GraphMappingRequest",
    "GraphDiagnostic",
    "MappedWorkEntry",
    "MappedGraphResult",
]

GRAPH_SCHEMA_VERSION = "project-graph/v1"
MAPPED_SCHEMA_VERSION = "mapped-project-graph/v1"

# Validation limits. Works/rows mirror the Planning MCP cap (200 rows); edges/work mirror the planning per-row
# edge cap (16); text mirrors the transport request budget (32768).
GRAPH_MAX_WORKS: int = 200
GRAPH_MAX_NODES: int = 200
GRAPH_MAX_EDGES_PER_WORK: int = 16
GRAPH_MAX_TEXT_CHARS: int = 32768
PLANNING_CELL_LIMIT: int = 16000  # characters per cell of the Planning table (its input_loader refuses more)

# Validation failures (raised as ValueError with the bare code + safe hint).
E_GRAPH_SCHEMA_INVALID = "E_GRAPH_SCHEMA_INVALID"
E_GRAPH_EMPTY = "E_GRAPH_EMPTY"
E_GRAPH_LIMIT_EXCEEDED = "E_GRAPH_LIMIT_EXCEEDED"
E_GRAPH_DUPLICATE_ID = "E_GRAPH_DUPLICATE_ID"
E_GRAPH_UNKNOWN_PARENT = "E_GRAPH_UNKNOWN_PARENT"
E_GRAPH_UNKNOWN_HIERARCHY = "E_GRAPH_UNKNOWN_HIERARCHY"
E_GRAPH_UNKNOWN_PREDECESSOR = "E_GRAPH_UNKNOWN_PREDECESSOR"
E_GRAPH_HIERARCHY_INVALID = "E_GRAPH_HIERARCHY_INVALID"
E_GRAPH_CYCLE = "E_GRAPH_CYCLE"
# Mapping-stage diagnostics (returned in MappedGraphResult, planning_csv=None).
E_GRAPH_UNMAPPED = "E_GRAPH_UNMAPPED"
# The typed-choice model was not confident enough; the work stays unmapped for review.
E_GRAPH_AMBIGUOUS = "E_GRAPH_AMBIGUOUS"
# Dependency/model failure (raised as RuntimeError, no inputs or secrets).
E_GRAPH_MAPPING_FAILED = "E_GRAPH_MAPPING_FAILED"

GraphEdgeType: TypeAlias = Literal["FS", "SS", "FF"]
# SF is intentionally unsupported: the Planning scheduler rejects it, so it
# is a schema error here instead of a silent downstream failure.
GraphEdge: TypeAlias = tuple[str, GraphEdgeType, StrictInt]


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must be non-empty")
    return value


class HierarchyNodeInput(BaseModel):
    """One hierarchy node. Level 1/2/3 = OCC/OSE/BWD."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    parent_id: str | None = None
    level: StrictInt = Field(ge=1, le=3)
    priority: StrictInt | None = None

    @field_validator("id", "name")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)


class WorkNodeInput(BaseModel):
    """One project work with its hierarchy attachment and dependencies."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    volume: float
    measurement: str
    hierarchy_id: str
    edges: list[GraphEdge] = Field(default_factory=list)

    @field_validator("id", "name", "measurement", "hierarchy_id")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("volume", mode="before")
    @classmethod
    def _validate_volume(cls, value: object) -> object:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("volume must be a number")
        if not math.isfinite(value) or value < 0:
            raise ValueError("volume must be finite and >= 0")
        return value


class GraphMappingRequest(BaseModel):
    """Whole-project input (`project-graph/v1`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["project-graph/v1"] = GRAPH_SCHEMA_VERSION
    hierarchy: list[HierarchyNodeInput] = Field(default_factory=list)
    works: list[WorkNodeInput] = Field(default_factory=list)


class GraphDiagnostic(BaseModel):
    """One mapping-stage diagnostic. Any entry forces planning_csv=None."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    work_id: str | None = None
    message: str

    @field_validator("code", "message")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)


class MappedWorkEntry(BaseModel):
    """The reference work chosen for one work (null standard = unmapped)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    work_id: str
    standard_code: str | None = None
    standard_name: str | None = None
    standard_measurement: str | None = None
    standard_category: str | None = None
    confidence: float | None = None


class MappingMetadata(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="allow")

    selection_model: str | None
    model_identifier_is_mutable: bool
    choice_min_confidence: float
    options_per_call: int
    catalog_id: str
    catalog_version: str


class MappedGraphResult(BaseModel):
    """Whole-project mapping output (`mapped-project-graph/v1`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["mapped-project-graph/v1"] = MAPPED_SCHEMA_VERSION
    input_graph: dict
    mapping_metadata: MappingMetadata = Field(default_factory=dict)
    mapped_works: list[MappedWorkEntry] = Field(default_factory=list)
    planning_csv: str | None = None
    diagnostics: list[GraphDiagnostic] = Field(default_factory=list)
