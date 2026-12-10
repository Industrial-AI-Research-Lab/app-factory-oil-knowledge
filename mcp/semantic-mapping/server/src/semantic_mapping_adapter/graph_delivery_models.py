"""Versioned delivery/error envelope; object references never contain signed URLs."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    MappedGraphResult,
)

E_GRAPH_CONFIG_INVALID = "E_GRAPH_CONFIG_INVALID"
E_GRAPH_CAPACITY_EXCEEDED = "E_GRAPH_CAPACITY_EXCEEDED"
E_GRAPH_ARTIFACT_FAILED = "E_GRAPH_ARTIFACT_FAILED"

# The closed sets of codes the tool can answer with; the tool description is built from them.
GRAPH_INPUT_CODES = (  # status=error, stage=validation: the project graph itself is wrong, never retried
    E_GRAPH_SCHEMA_INVALID,
    E_GRAPH_EMPTY,
    E_GRAPH_LIMIT_EXCEEDED,
    E_GRAPH_DUPLICATE_ID,
    E_GRAPH_UNKNOWN_PARENT,
    E_GRAPH_UNKNOWN_HIERARCHY,
    E_GRAPH_UNKNOWN_PREDECESSOR,
    E_GRAPH_HIERARCHY_INVALID,
    E_GRAPH_CYCLE,
)
GRAPH_SERVICE_CODES = (  # status=error, any other stage: the service or a dependency failed (retryable tells which)
    E_GRAPH_CONFIG_INVALID,
    E_GRAPH_CAPACITY_EXCEEDED,
    E_GRAPH_MAPPING_FAILED,
    E_GRAPH_ARTIFACT_FAILED,
)
GRAPH_DIAGNOSTIC_CODES = (  # status=needs_review: per work in result.diagnostics, no planning table exists
    E_GRAPH_UNMAPPED,
    E_GRAPH_AMBIGUOUS,
)


class GraphArtifact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    artifact_id: str
    name: str
    format: Literal["csv", "json"]
    uri: str = Field(pattern=r"^s3://")
    size_bytes: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    work_count: int = Field(ge=1, le=200)


class GraphToolError(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    stage: Literal["validation", "configuration", "mapping", "storage", "admission"]
    message: str
    retryable: bool = False


class GraphToolResponse(BaseModel):
    """Only ready responses may be passed to Planning. Error responses have no output."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["semantic-graph-tool/v1"] = "semantic-graph-tool/v1"
    status: Literal["ready", "needs_review", "error"]
    result: MappedGraphResult | None = None
    graph_artifact: GraphArtifact | None = None
    planning_artifact: GraphArtifact | None = None
    error: GraphToolError | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "GraphToolResponse":
        if self.status == "error":
            if self.error is None or any((self.result, self.graph_artifact, self.planning_artifact)):
                raise ValueError("error responses require only an error")
        else:
            if self.result is None or self.graph_artifact is None or self.error is not None:
                raise ValueError("successful responses require mapped graph and stored graph")
            if self.status == "ready":
                if self.planning_artifact is None or self.result.diagnostics:
                    raise ValueError("ready requires a Planning artifact without diagnostics")
            elif not self.result.diagnostics or self.planning_artifact is not None:
                raise ValueError("needs_review requires diagnostics and no Planning artifact")
        return self
