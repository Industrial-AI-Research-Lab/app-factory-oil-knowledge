
import copy
import csv
import io
import json
import logging

import pytest

from conftest import CATALOG, SETTINGS, ScriptedJev
from semantic_mapping_adapter import ReferenceCatalog, build_typed_chooser, map_project_graph
import semantic_mapping_adapter.graph as graph_module


def test_correct_graph_preserves_identity_structure_and_adds_standards(project_graph, mapped_graph):
    assert mapped_graph.input_graph["works"] == [
        {**work, "volume": float(work["volume"]), "edges": work.get("edges", [])} for work in project_graph["works"]
    ]
    assert [(work.work_id, work.standard_code, work.standard_name) for work in mapped_graph.mapped_works] == [
        ("W1", "T1", "Эталон Заливка"),
        ("W2", "T2", "Эталон Колонны"),
    ]
    assert mapped_graph.mapped_works[0].standard_category == "Бетонные работы"
    assert mapped_graph.diagnostics == []
    rows = list(csv.DictReader(io.StringIO(mapped_graph.planning_csv), delimiter=";"))
    assert [row["activity_id"] for row in rows] == ["W1", "W2"]
    assert [float(row["volume"]) for row in rows] == [2.75, 5.0]
    assert json.loads(rows[1]["edges"]) == [["W1", "SS", -2]]
    assert json.loads(rows[0]["structure"]) == [
        ["O1", "Месторождение", 1, 1], ["S1", "Насосная", 2, 1], ["B1", "Конструкции", 3, 7],
    ]
    assert json.loads(rows[0]["granular_unit"]) == {
        "code": "T1", "name": "Эталон Заливка", "measurement": "m3", "category": "Бетонные работы",
    }


@pytest.mark.parametrize(
    "case,code",
    [
        ("empty", "E_GRAPH_EMPTY"),
        ("parent", "E_GRAPH_UNKNOWN_PARENT"),
        ("hierarchy", "E_GRAPH_UNKNOWN_HIERARCHY"),
        ("predecessor", "E_GRAPH_UNKNOWN_PREDECESSOR"),
        ("duplicate", "E_GRAPH_DUPLICATE_ID"),
        ("cycle", "E_GRAPH_CYCLE"),
        ("schema", "E_GRAPH_SCHEMA_INVALID"),
        ("level", "E_GRAPH_HIERARCHY_INVALID"),
        ("unsupported_edge", "E_GRAPH_SCHEMA_INVALID"),
        ("repeated_link", "E_GRAPH_SCHEMA_INVALID"),
        ("retired_top_k", "E_GRAPH_SCHEMA_INVALID"),
    ],
)
def test_invalid_graph_never_calls_jev(project_graph, map_graph, case, code):
    project = copy.deepcopy(project_graph)
    if case == "empty":
        project["works"] = []
    elif case == "parent":
        project["hierarchy"][1]["parent_id"] = "MISSING"
    elif case == "hierarchy":
        project["works"][0]["hierarchy_id"] = "MISSING"
    elif case == "predecessor":
        project["works"][1]["edges"][0][0] = "MISSING"
    elif case == "duplicate":
        project["works"][1]["id"] = " W1 "
    elif case == "cycle":
        project["works"][0]["edges"] = [["W2", "FS", 0]]
    elif case == "schema":
        project["works"][0]["volume"] = "private-invalid-value"
    elif case == "level":
        project["hierarchy"][0]["level"] = 2
    elif case == "unsupported_edge":
        project["works"][1]["edges"][0][1] = "SF"
    elif case == "repeated_link":
        project["works"][1]["edges"] = [["W1", "FS", 0], ["W1", "FS", 2]]
    else:
        project["top_k"] = 5
    jev = ScriptedJev()
    with pytest.raises(ValueError, match=code) as exc:
        map_graph(project, jev)
    assert jev.calls == [] and "private-invalid-value" not in str(exc.value)


def test_start_and_finish_links_of_one_pair_are_kept(project_graph, map_graph):
    project_graph["works"][1]["edges"] = [["W1", "SS", 1], ["W1", "FF", 2]]
    rows = list(csv.DictReader(io.StringIO(map_graph(project_graph).planning_csv), delimiter=";"))
    assert json.loads(rows[1]["edges"]) == [["W1", "SS", 1], ["W1", "FF", 2]]


def test_only_reference_works_of_the_same_unit_are_offered(project_graph, map_graph):
    jev = ScriptedJev()
    map_graph(project_graph, jev)
    assert [list(call.options) for call in jev.calls] == [["c1", "c2", "none"]] * 2
    assert not any("Сварка" in text for text in jev.calls[0].options.values())


def test_a_unit_the_catalog_does_not_know_is_reported_without_a_call(project_graph, map_graph, caplog):
    project_graph["works"][0]["measurement"] = "м3"
    jev = ScriptedJev()
    with caplog.at_level(logging.WARNING):
        result = map_graph(project_graph, jev)
    assert result.planning_csv is None and len(jev.calls) == 1
    (diagnostic,) = result.diagnostics
    assert (diagnostic.code, diagnostic.work_id) == ("E_GRAPH_UNMAPPED", "W1") and "unit" in diagnostic.message
    assert [w.standard_code for w in result.mapped_works] == [None, "T2"]


def test_mapping_is_deterministic(project_graph, map_graph):
    assert map_graph(project_graph).model_dump(mode="json") == map_graph(project_graph).model_dump(mode="json")


def test_metadata_records_the_model_the_thresholds_and_the_catalog(project_graph, monkeypatch):
    monkeypatch.setattr(graph_module, "build_typed_chooser", lambda settings: ScriptedJev())
    settings = type(SETTINGS)(**{**vars(SETTINGS), "jev_model": "jev-latest"})
    result = map_project_graph(project_graph, settings, catalog=ReferenceCatalog("joint", "7", CATALOG.works))
    assert result.mapping_metadata == {
        "selection_model": "jev-latest", "model_identifier_is_mutable": True, "choice_min_confidence": 0.85,
        "options_per_call": 24, "catalog_id": "joint", "catalog_version": "7",
    }


def test_a_chat_model_is_recorded_as_mutable_because_the_gateway_decides_what_serves_it(project_graph, monkeypatch):
    monkeypatch.setattr(graph_module, "build_typed_chooser", lambda settings: ScriptedJev())
    settings = type(SETTINGS)(**{**vars(SETTINGS), "choice_api": "chat", "chat_model": "openrouter/vendor/model"})
    metadata = map_project_graph(project_graph, settings, catalog=CATALOG).mapping_metadata
    assert metadata["selection_model"] == "openrouter/vendor/model" and metadata["model_identifier_is_mutable"] is True


def test_an_external_chooser_is_not_attributed_to_the_configured_model(mapped_graph):
    assert mapped_graph.mapping_metadata["selection_model"] is None


def test_the_chooser_of_the_settings_sends_the_key_model_and_base_url():
    from semantic_mapping_adapter.config import RuntimeSettings

    sent = {}

    def post(url, *, json, headers, timeout):
        sent.update(url=url, model=json["model"], auth=headers["Authorization"], timeout=timeout)
        raise OSError("stop")

    settings = RuntimeSettings(
        SEMANTIC_NORMATIVE_CATALOG="/c.json", TYPESAFE_API_KEY="k", TYPESAFE_BASE_URL="https://jev.test/",
        JEV_TIMEOUT_SECONDS=7,
    )
    with pytest.raises(ValueError, match="E_GRAPH_CHOICE_FAILED"):
        build_typed_chooser(settings, post=post).choose("q", {"c1": "x", "none": "n"}, "i")
    assert sent == {"url": "https://jev.test/v1/systemone", "model": "jev-1.13.0", "auth": "Bearer k", "timeout": 7.0}
