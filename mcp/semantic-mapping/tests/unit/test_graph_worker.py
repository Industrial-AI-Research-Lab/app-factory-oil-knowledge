"""Graph worker: UTF-8 reply on stdout; log records relayed only as catalogued templates with safe arguments."""

import logging
from types import SimpleNamespace
from unittest.mock import ANY, Mock

from semantic_mapping_adapter import graph, graph_worker
from semantic_mapping_adapter.graph_execution import replay

NO_REFERENCE = "[SEMANTIC_MCP][MAPPING] scope=works no_reference=%d -- the catalog has no work in the unit"
CATALOG_FAILED = "[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used"
MAPPING = "semantic_mapping_adapter.graph_mapping"


def _request(project_graph):
    return {
        "project": project_graph,
        "deadline": 123.0,
        "settings": {"SEMANTIC_NORMATIVE_CATALOG": "/catalog.json", "TYPESAFE_API_KEY": "secret"},
    }


def _result(value):
    return SimpleNamespace(model_dump=lambda mode=None: value)


def _run(monkeypatch, invoke_worker, project_graph, operation):
    monkeypatch.setattr(graph, "map_project_graph", operation)
    return invoke_worker(graph_worker, _request(project_graph))


def test_reply_is_utf8_json_and_the_result_reaches_the_supervisor(monkeypatch, invoke_worker, project_graph):
    operation = Mock(return_value=_result({"value": "Эталон"}))
    reply = _run(monkeypatch, invoke_worker, project_graph, operation)
    operation.assert_called_once_with(project_graph, ANY, deadline=123.0, choice_post=ANY)
    assert operation.call_args.kwargs["choice_post"].keywords == {"new_session": False}
    assert reply.body["result"] == {"value": "Эталон"}
    assert "Эталон" in reply.output  # UTF-8 on the wire, not escaped
    assert "secret" not in reply.output


def test_catalogued_template_and_safe_arguments_are_relayed(monkeypatch, invoke_worker, project_graph):
    def operation(*args, **kwargs):
        logging.getLogger(MAPPING).warning(NO_REFERENCE, 2)
        return _result({})

    reply = _run(monkeypatch, invoke_worker, project_graph, operation)
    assert reply.body["log_records"] == [{
        "logger": MAPPING, "level": "WARNING", "template": NO_REFERENCE, "args": [2],
    }]


def test_secret_shaped_arguments_are_redacted_however_they_look(monkeypatch, invoke_worker, project_graph):
    def operation(*args, **kwargs):
        logging.getLogger(MAPPING).warning(CATALOG_FAILED, "Pa55w0rdSecretKeyABC")
        logging.getLogger(MAPPING).warning(CATALOG_FAILED, "postgres://u:hunter2@db/x")
        logging.getLogger(MAPPING).warning(CATALOG_FAILED, "Xk9mQ2vR7wLpZ3nT8bYc")
        return _result({})

    reply = _run(monkeypatch, invoke_worker, project_graph, operation)
    assert [record["args"] for record in reply.body["log_records"]] == [["<redacted>"]] * 3
    assert "Pa55w0rdSecretKeyABC" not in reply.output and "hunter2" not in reply.output


def test_a_secret_inside_a_template_is_replaced_by_the_unlisted_template(monkeypatch, invoke_worker, project_graph):
    def operation(*args, **kwargs):
        logging.getLogger(MAPPING).warning("failed: postgres://u:hunter2@db/x")
        return _result({})

    reply = _run(monkeypatch, invoke_worker, project_graph, operation)
    assert reply.body["log_records"] == [{
        "logger": MAPPING, "level": "WARNING", "template": "unlisted log template", "args": [],
    }]
    assert "hunter2" not in reply.output


def test_foreign_loggers_are_not_relayed(monkeypatch, invoke_worker, project_graph):
    def operation(*args, **kwargs):
        logging.getLogger("urllib3.connectionpool").warning("Connection to %s", "https://secret.invalid")
        return _result({})

    reply = _run(monkeypatch, invoke_worker, project_graph, operation)
    assert reply.body["log_records"] == []
    assert "secret.invalid" not in reply.output


def test_replay_emits_on_the_supervisor_loggers_and_counts_malformed_entries(caplog):
    entries = [
        {"logger": "semantic_mapping_adapter.graph", "level": "INFO", "template": "[SEMANTIC_MCP][ADAPTER] op=map_project_graph diagnostics=%d -- finished", "args": [3]},
        {"logger": "semantic_mapping_adapter.graph_mapping", "level": "WARNING", "template": NO_REFERENCE, "args": [2]},
        {"logger": "urllib3", "level": "WARNING", "template": NO_REFERENCE, "args": [2]},
        {"logger": "semantic_mapping_adapter.graph", "level": "WARNING", "template": "not catalogued %s", "args": ["x"]},
        {"logger": "semantic_mapping_adapter.graph", "level": "WARNING", "template": NO_REFERENCE, "args": []},
        "not-a-dict",
    ]
    with caplog.at_level(logging.INFO):
        emitted = replay(entries, dropped=5)
    assert emitted == 2
    relayed = [(r.name, r.levelno, r.args) for r in caplog.records if r.name.startswith("semantic_mapping_adapter.")]
    assert relayed[:2] == [
        ("semantic_mapping_adapter.graph", logging.INFO, (3,)),
        ("semantic_mapping_adapter.graph_mapping", logging.WARNING, (2,)),
    ]
    assert any(r.levelno == logging.WARNING and r.args == (2, 4, 5) for r in caplog.records)
    assert "Logging error" not in caplog.text


def test_a_reply_without_a_record_list_is_logged_not_silently_dropped(caplog):
    with caplog.at_level(logging.WARNING):
        assert replay("not-a-list", dropped=0) == 0
    assert any("reason=log_records_not_a_list" in r.getMessage() for r in caplog.records)
