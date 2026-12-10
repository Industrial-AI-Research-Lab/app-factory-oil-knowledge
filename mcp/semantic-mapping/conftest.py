
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared_code"))


pytest_plugins = ("test_support.pytest_fixtures", "test_support.s3", "test_support.workers")

from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "server" / "src"))

from semantic_mapping_adapter import ChoiceResult, ReferenceCatalog, ReferenceWork, map_project_graph  # noqa: E402


def reference(code, name, unit="m3", category="Бетонные работы"):
    return ReferenceWork(work_id=code, name=name, unit=unit, category=category)


CATALOG = ReferenceCatalog(
    "norms", "1",
    (
        reference("T1", "Эталон Заливка"),
        reference("T2", "Эталон Колонны"),
        reference("T3", "Эталон Сварка", unit="m", category=""),
    ),
)

SETTINGS = SimpleNamespace(
    jev_options_per_call=24, jev_min_confidence=0.85, jev_total_seconds=300.0, jev_model="jev-1.13.0",
    choice_api="jev",
)


class ScriptedJev:
    """Picks the option that names the queried work, or always `choice` when given; records every call."""

    def __init__(self, choice=None, confidence=0.95):
        self.choice, self.confidence, self.calls = choice, confidence, []

    def choose(self, query, options, instructions, deadline=None):
        self.calls.append(SimpleNamespace(query=query, options=options, instructions=instructions, deadline=deadline))
        name = query.removeprefix("Project work: ").split(" (unit")[0]
        choice = self.choice or next((key for key, text in options.items() if name in text), "none")
        return ChoiceResult(choice=choice, confidence=self.confidence, probabilities={choice: 1.0})


@pytest.fixture
def project_graph():
    return {
        "schema_version": "project-graph/v1",
        "hierarchy": [
            {"id": "O1", "name": "Месторождение", "level": 1},
            {"id": "S1", "name": "Насосная", "level": 2, "parent_id": "O1"},
            {"id": "B1", "name": "Конструкции", "level": 3, "parent_id": "S1", "priority": 7},
        ],
        "works": [
            {"id": "W1", "name": "Заливка", "volume": 2.75, "measurement": "m3", "hierarchy_id": "B1"},
            {
                "id": "W2",
                "name": "Колонны",
                "volume": 5,
                "measurement": "m3",
                "hierarchy_id": "B1",
                "edges": [["W1", "SS", -2]],
            },
        ],
    }


@pytest.fixture
def map_graph():
    """`map_project_graph` over the test catalog and a scripted Jev; keyword arguments replace either."""

    def run(project, chooser=None, *, settings=SETTINGS, catalog=CATALOG, **kwargs):
        return map_project_graph(project, settings, catalog=catalog, chooser=chooser or ScriptedJev(), **kwargs)

    return run


@pytest.fixture
def mapped_graph(project_graph, map_graph):
    return map_graph(project_graph)


class FakeS3:
    def __init__(self, fail_at=None, fail_cleanup=False):
        self.objects = {}
        self.puts = []
        self.deletes = []
        self.fail_at = fail_at
        self.fail_cleanup = fail_cleanup
        self.closed = False

    def put_object(self, **kwargs):
        self.puts.append(kwargs)
        # Simulate ambiguous completion: bytes committed, response lost.
        self.objects[kwargs["Key"]] = kwargs["Body"]
        if len(self.puts) == self.fail_at:
            raise RuntimeError("private-storage-secret")

    def delete_object(self, **kwargs):
        self.deletes.append(kwargs["Key"])
        if self.fail_cleanup:
            raise RuntimeError("private-storage-secret")
        self.objects.pop(kwargs["Key"], None)

    def close(self):
        self.closed = True


@pytest.fixture
def s3_client():
    return FakeS3()


@pytest.fixture
def catalog_file(tmp_path):
    path = tmp_path / "catalog.json"
    works = [{"work_id": "T", "unit": "m3", "name": "Эталон", "category": "Бетонные работы"}]
    document = {"schema": "normative-catalog/v1", "catalog_id": "c", "version": "1", "works": works}
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)
