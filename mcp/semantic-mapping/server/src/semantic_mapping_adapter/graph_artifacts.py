"""Standalone S3 artifact publication. Invoke synchronous SDK only in a worker.

Write CSV first, graph document last (commit marker). Paths are unique per
publication, never caller supplied. Do not return any handle on write failure.
Tenant/project registry integration belongs to AppFactory, not this store.
"""

import hashlib
import json
import logging
import uuid

from .artifact_config import ArtifactSettings, load_artifact_settings
from .graph_delivery_models import E_GRAPH_ARTIFACT_FAILED, GraphArtifact
from .graph_models import MappedGraphResult

logger = logging.getLogger(__name__)


class GraphArtifactError(RuntimeError):
    def __init__(self):
        super().__init__(E_GRAPH_ARTIFACT_FAILED)


class GraphArtifactLimitError(GraphArtifactError):
    """An operator-selected output limit was exceeded; repeating the input cannot help."""


def _json_bytes(document: dict, limit: int) -> bytes:
    """Bound serialized UTF-8 as it is generated, avoiding a full text copy."""
    out = bytearray()
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    for chunk in encoder.iterencode(document):
        raw = chunk.encode("utf-8")
        if len(out) + len(raw) > limit:
            raise GraphArtifactLimitError()
        out.extend(raw)
    return bytes(out)


class S3GraphArtifactStore:
    """Bucket/prefix are operator configuration, not LLM-selected destinations."""

    def __init__(self, settings: ArtifactSettings, client):
        self.settings = settings
        self.client = client

    def _reference(self, publication: str, name: str, fmt: str, raw: bytes, count: int):
        key = f"{self.settings.prefix}/{publication}/{name}"
        return key, GraphArtifact(
            artifact_id=f"{publication}:{fmt}",
            name=name,
            format=fmt,
            uri=f"s3://{self.settings.bucket}/{key}",
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
            work_count=count,
        )

    def publish(self, result: MappedGraphResult) -> tuple[GraphArtifact, GraphArtifact | None]:
        publication = uuid.uuid4().hex
        keys = []
        planning = None
        count = len(result.mapped_works)
        try:
            if result.planning_csv is not None:
                if result.diagnostics:
                    raise GraphArtifactError()
                raw = result.planning_csv.encode("utf-8")
                if len(raw) > self.settings.max_bytes:
                    raise GraphArtifactLimitError()
                key, planning = self._reference(publication, "planning.csv", "csv", raw, count)
            graph_raw = _json_bytes(
                {
                    "schema_version": "semantic-graph-artifact/v1",
                    "mapping": result.model_dump(mode="json", exclude={"planning_csv"}),
                    "planning_artifact": planning.model_dump(mode="json") if planning else None,
                },
                self.settings.max_bytes,
            )
            graph_key, graph = self._reference(publication, "mapped-graph.json", "json", graph_raw, count)
            if planning is not None:
                keys.append(key)  # Includes a write committed by S3 whose response was lost.
                self.client.put_object(
                    Bucket=self.settings.bucket, Key=key, Body=raw,
                    ContentType="text/csv; charset=utf-8", Metadata={"sha256": planning.sha256},
                )
            keys.append(graph_key)
            self.client.put_object(
                Bucket=self.settings.bucket,
                Key=graph_key,
                Body=graph_raw,
                ContentType="application/json",
                Metadata={"sha256": graph.sha256},
            )
        except GraphArtifactLimitError:
            logger.warning("[SEMANTIC_MCP][ARTIFACT] reason=size -- output refused before S3 writes")
            raise
        except Exception:
            for key in reversed(keys):
                try:
                    self.client.delete_object(Bucket=self.settings.bucket, Key=key)
                except Exception as exc:
                    logger.warning(
                        "[SEMANTIC_MCP][ARTIFACT] publication=%s error_type=%s -- cleanup failed; bucket lifecycle required",
                        publication,
                        type(exc).__name__,
                    )
            logger.error("[SEMANTIC_MCP][ARTIFACT] publication=%s -- publication failed", publication)
            raise GraphArtifactError() from None
        logger.info("[SEMANTIC_MCP][ARTIFACT] publication=%s works=%d -- published", publication, count)
        return graph, planning


def load_graph_artifact_store() -> S3GraphArtifactStore:
    """Create a lazy, finite-timeout SDK client; caller owns closing it."""
    from mcp_transport.s3_operations import S3WriteClient

    settings = load_artifact_settings()
    kwargs = {}
    if settings.access_key is not None:
        kwargs = {
            "aws_access_key_id": settings.access_key.get_secret_value(),
            "aws_secret_access_key": settings.secret_key.get_secret_value(),
            "aws_session_token": settings.session_token.get_secret_value() if settings.session_token else None,
        }
    client = S3WriteClient(
        timeout=settings.read_timeout,
        endpoint_url=settings.endpoint,
        region_name=settings.region,
        **kwargs,
    )
    return S3GraphArtifactStore(settings, client)
