"""Size is a non-retryable validation failure, and both serialized files are bounded before the first S3 write."""

from threading import BoundedSemaphore

from conftest import FakeS3
from semantic_mapping_adapter.artifact_config import ArtifactSettings
from semantic_mapping_adapter.graph_artifacts import S3GraphArtifactStore
from semantic_mapping_adapter.graph_delivery import deliver_project_graph


def test_oversized_graph_is_not_reported_as_a_retryable_storage_outage(project_graph, mapped_graph):
    client = FakeS3()
    result = mapped_graph.model_copy(update={"input_graph": {"large": "я" * 10000}})
    store = S3GraphArtifactStore(ArtifactSettings(SEMANTIC_ARTIFACT_BUCKET="mapping-test", SEMANTIC_ARTIFACT_MAX_BYTES=1024), client)
    response = deliver_project_graph(
        project_graph, BoundedSemaphore(1), lambda: object(), store_loader=lambda: store, mapper=lambda *args: result,
    )
    assert response.status == "error" and response.error.code == "E_GRAPH_LIMIT_EXCEEDED"
    assert response.error.retryable is False
    assert client.puts == []
