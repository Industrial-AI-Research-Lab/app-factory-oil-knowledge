
import hashlib
import json
import os
from threading import BoundedSemaphore

import pytest
from pydantic import ValidationError

from conftest import FakeS3
from semantic_mapping_adapter.artifact_config import ArtifactSettings
from semantic_mapping_adapter.graph_artifacts import GraphArtifactError, S3GraphArtifactStore
from semantic_mapping_adapter.graph_delivery import deliver_project_graph
from semantic_mapping_adapter.graph_delivery_models import GraphToolResponse


def store(client, **kwargs):
    return S3GraphArtifactStore(ArtifactSettings(SEMANTIC_ARTIFACT_BUCKET="mapping-test", **kwargs), client)


def test_publication_retains_retrievable_csv_and_graph(mapped_graph, s3_client):
    graph, planning = store(s3_client).publish(mapped_graph)
    assert [p["ContentType"] for p in s3_client.puts] == ["text/csv; charset=utf-8", "application/json"]
    assert planning.uri.startswith("s3://mapping-test/semantic-mapping/")
    assert "?" not in planning.uri
    csv_raw = s3_client.puts[0]["Body"]
    assert csv_raw.decode() == mapped_graph.planning_csv
    assert hashlib.sha256(csv_raw).hexdigest() == planning.sha256
    document = json.loads(s3_client.puts[1]["Body"])
    assert document["mapping"]["input_graph"] == mapped_graph.input_graph
    assert document["mapping"] == mapped_graph.model_dump(mode="json", exclude={"planning_csv"})
    assert document["planning_artifact"]["artifact_id"] == planning.artifact_id
    assert graph.work_count == planning.work_count == 2
    assert graph.size_bytes == len(s3_client.puts[1]["Body"])


def test_published_mapped_graph_contract_matches_the_response_model():
    from pathlib import Path

    contract_path = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "mcp" / "semantic-graph-tool.v1.schema.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    definitions = GraphToolResponse.model_json_schema()["$defs"]
    for name in ("MappedGraphResult", "MappedWorkEntry", "MappingMetadata"):
        assert contract["$defs"][name] == definitions[name]


def test_diagnostic_graph_is_saved_without_planning_csv(mapped_graph, s3_client):
    from semantic_mapping_adapter.graph_models import GraphDiagnostic

    result = mapped_graph.model_copy(
        update={
            "planning_csv": None,
            "diagnostics": [GraphDiagnostic(code="E_GRAPH_UNMAPPED", work_id="W1", message="no candidate")],
        }
    )
    graph, planning = store(s3_client).publish(result)
    assert planning is None and graph.format == "json"
    assert len(s3_client.puts) == 1
    assert json.loads(s3_client.puts[0]["Body"])["mapping"]["diagnostics"][0]["work_id"] == "W1"


@pytest.mark.parametrize("fail_at", [1, 2])
def test_ambiguous_failed_writes_are_compensated(mapped_graph, fail_at):
    client = FakeS3(fail_at=fail_at)
    with pytest.raises(GraphArtifactError, match="^E_GRAPH_ARTIFACT_FAILED$"):
        store(client).publish(mapped_graph)
    assert client.objects == {}
    assert len(client.deletes) == fail_at


def test_cleanup_failure_logs_only_safe_metadata(mapped_graph, caplog):
    client = FakeS3(fail_at=2, fail_cleanup=True)
    with pytest.raises(GraphArtifactError):
        store(client).publish(mapped_graph)
    assert "cleanup failed" in caplog.text
    assert "private-storage-secret" not in caplog.text


def test_bounded_json_publication(mapped_graph):
    client = FakeS3()
    oversized = mapped_graph.model_copy(update={"input_graph": {"large": "x" * 10000}})
    with pytest.raises(GraphArtifactError):
        store(client, SEMANTIC_ARTIFACT_MAX_BYTES=1024).publish(oversized)
    assert client.objects == {}


def test_ready_response_and_slot_release(project_graph, mapped_graph, s3_client):
    slots = BoundedSemaphore(1)
    response = deliver_project_graph(
        project_graph,
        slots,
        lambda: object(),
        store_loader=lambda: store(s3_client),
        mapper=lambda *args: mapped_graph,
    )
    assert response.status == "ready" and response.error is None
    assert response.planning_artifact.uri.endswith("planning.csv")
    assert s3_client.closed
    assert slots.acquire(blocking=False)
    slots.release()


@pytest.mark.parametrize(
    "project,code",
    [
        ({"works": []}, "E_GRAPH_EMPTY"),
        ({"works": [{"unexpected": "secret-schema-value"}]}, "E_GRAPH_SCHEMA_INVALID"),
    ],
)
def test_invalid_graph_precedes_configuration_and_storage(project, code):
    def forbidden():
        pytest.fail("invalid graph reached configuration/storage")

    response = deliver_project_graph(project, BoundedSemaphore(1), forbidden, store_loader=forbidden)
    assert response.status == "error" and response.error.code == code
    assert response.result is response.graph_artifact is response.planning_artifact is None
    assert "secret-schema-value" not in response.model_dump_json()


def test_busy_response_has_structured_admission_error(project_graph):
    slots = BoundedSemaphore(1)
    slots.acquire()
    response = deliver_project_graph(project_graph, slots, lambda: pytest.fail("no IO"))
    assert response.error.code == "E_GRAPH_CAPACITY_EXCEEDED" and response.error.retryable
    assert not slots.acquire(blocking=False)
    slots.release()


def test_a_failed_choice_model_reaches_the_caller_as_a_mapping_error_not_as_its_internal_code(project_graph):
    """E_GRAPH_CHOICE_FAILED is raised below the tool; the agent only ever sees E_GRAPH_MAPPING_FAILED
    (stage mapping, retryable)."""

    def mapper(*args):
        raise ValueError("E_GRAPH_CHOICE_FAILED")

    response = deliver_project_graph(
        project_graph,
        BoundedSemaphore(1),
        lambda: object(),
        store_loader=lambda: store(FakeS3()),
        mapper=mapper,
    )
    assert response.status == "error" and response.error.code == "E_GRAPH_MAPPING_FAILED"
    assert response.error.stage == "mapping" and response.error.retryable is True
    assert "E_GRAPH_CHOICE_FAILED" not in response.model_dump_json()


@pytest.mark.parametrize("stage", ["configuration", "mapping", "storage"])
def test_dependency_failure_never_returns_ready_handles(project_graph, mapped_graph, stage, caplog):
    """A failing dependency gives a structured error, frees the slot, and the log names the failure type, not its
    text."""
    client = FakeS3(fail_at=2 if stage == "storage" else None)
    slots = BoundedSemaphore(1)

    def settings():
        if stage == "configuration":
            raise ValueError("private-configuration-secret")
        return object()

    def mapper(*args):
        if stage == "mapping":
            raise RuntimeError("private-model-secret")
        return mapped_graph

    response = deliver_project_graph(
        project_graph,
        slots,
        settings,
        store_loader=lambda: store(client),
        mapper=mapper,
    )
    assert response.status == "error" and response.error.stage == stage
    assert response.result is response.graph_artifact is response.planning_artifact is None
    assert "private-" not in response.model_dump_json()
    tool_failures = [
        r for r in caplog.records if "[SEMANTIC_MCP][TOOL]" in r.msg and len(r.args) == 3 and r.args[1] == stage
    ]
    assert tool_failures and tool_failures[0].args[2] != "-"
    assert "private-" not in caplog.text
    assert slots.acquire(blocking=False)
    slots.release()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"bucket": "bad/bucket"},
        {"prefix": "../other"},
        {"prefix": "/other"},
        {"endpoint": "https://user:secret@storage.invalid"},
        {"endpoint": "http:///missing-host"},
        {"access_key": "key"},
    ],
)
def test_artifact_destination_and_credentials_are_validated(kwargs):
    with pytest.raises(ValidationError):
        ArtifactSettings.model_validate({"bucket": "mapping-test", **kwargs})


@pytest.fixture
def clean_env(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("SEMANTIC_", "AWS_", "BUCKET", "REGION", "ENDPOINT", "PREFIX")):
            monkeypatch.delenv(name)
    return monkeypatch


def test_a_bare_bucket_variable_does_not_fill_the_bucket(clean_env):
    """BUCKET / REGION / ENDPOINT are ordinary container variables; only the documented names configure artifacts."""
    clean_env.setenv("BUCKET", "by-name-bucket")
    with pytest.raises(ValidationError):
        ArtifactSettings()
    clean_env.setenv("SEMANTIC_ARTIFACT_BUCKET", "real-bucket")
    clean_env.setenv("REGION", "eu-x")
    clean_env.setenv("ENDPOINT", "https://elsewhere.example")
    clean_env.setenv("PREFIX", "elsewhere")
    settings = ArtifactSettings()
    assert (settings.bucket, settings.region, settings.endpoint, settings.prefix) == (
        "real-bucket",
        "us-east-1",
        None,
        "semantic-mapping",
    )


def test_neither_settings_class_accepts_its_fields_by_name():
    """ArtifactSettings field names differ from their aliases; RuntimeSettings must not drift the same way."""
    from semantic_mapping_adapter.config import RuntimeSettings

    assert not ArtifactSettings.model_config.get("populate_by_name")
    assert not RuntimeSettings.model_config.get("populate_by_name")


def _graph_with_wide_edges():
    ids = [f"{n:03d}" + "x" * 997 for n in range(16)]  # 16 predecessors of 1000 characters: the edges cell is ~16 KB
    return {
        "schema_version": "project-graph/v1",
        "hierarchy": [{"id": "O1", "name": "Field", "level": 1}],
        "works": [
            {"id": "W1", "name": "A", "volume": 1, "measurement": "m", "hierarchy_id": "O1"},
            *[
                {"id": pid, "name": "P", "volume": 1, "measurement": "m", "hierarchy_id": "O1"}
                for pid in ids
            ],
            {"id": "W2", "name": "B", "volume": 1, "measurement": "m", "hierarchy_id": "O1",
             "edges": [[pid, "FS", 0] for pid in ids]},
        ],
    }


def test_a_cell_too_wide_for_planning_is_refused_before_any_model_call():
    """Decided from the input alone, before any Jev call; the refusal is not retryable."""
    calls = []
    response = deliver_project_graph(
        _graph_with_wide_edges(),
        BoundedSemaphore(1),
        lambda: calls.append("settings"),
        store_loader=lambda: calls.append("store"),
        mapper=lambda *a: calls.append("mapper"),
    )
    assert response.status == "error" and response.error.code == "E_GRAPH_LIMIT_EXCEEDED"
    assert response.error.stage == "validation" and response.error.retryable is False
    assert calls == [], "validation fails before settings, store or mapper"


def test_a_cell_that_only_the_mapping_makes_too_wide_is_not_retryable_either(project_graph):
    """The reference-work cell depends on the choice, so it can only be measured after it."""
    from semantic_mapping_adapter.graph_csv import PlanningCellLimitExceeded

    def mapper(*args):
        raise PlanningCellLimitExceeded()

    response = deliver_project_graph(
        project_graph, BoundedSemaphore(1), lambda: object(), store_loader=lambda: store(FakeS3()), mapper=mapper
    )
    assert response.status == "error" and response.error.code == "E_GRAPH_LIMIT_EXCEEDED"
    assert response.error.stage == "validation" and response.error.retryable is False
