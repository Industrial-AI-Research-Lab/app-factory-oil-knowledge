"""The relay's closed sets: every template the worker can log is catalogued, and nothing else reaches the parent."""

import ast
import json
import logging
from pathlib import Path

import pytest
from mcp_transport import isolated_process
from semantic_mapping_adapter import log_relay
from semantic_mapping_adapter.log_catalog import ERROR_TYPES, TEMPLATES, UNLISTED_TEMPLATE
from semantic_mapping_adapter.log_relay import (
    REDACTED,
    RecordCollector,
    StreamReplay,
    replay,
    safe_argument,
)

ADAPTER = Path(log_relay.__file__).resolve().parent
PACKAGE = "semantic_mapping_adapter"
ROOTS = {PACKAGE: ADAPTER, "mcp_transport": Path(isolated_process.__file__).parent}
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}


def _package_imports(path: Path, package: str) -> set[tuple[str, str]]:
    """Names of this package's modules that `path` imports (relative or absolute form)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1 and node.module:
                found.add((package, node.module.split(".")[0]))
            elif node.level == 1 and node.module is None:
                found.update((package, alias.name) for alias in node.names)
            elif node.level == 0 and node.module:
                for name in ROOTS:
                    if node.module.startswith(name + "."):
                        found.add((name, node.module[len(name) + 1 :].split(".")[0]))
                    elif node.module == name:
                        found.update((name, alias.name) for alias in node.names)
        elif isinstance(node, ast.Import):
            for name in ROOTS:
                found.update((name, alias.name[len(name) + 1 :].split(".")[0]) for alias in node.names
                             if alias.name.startswith(name + "."))
    return found


def worker_modules() -> list[Path]:
    """Every adapter module that is imported, directly or transitively, by graph_worker: the code that runs in the worker."""
    seen, todo = set(), [(PACKAGE, "graph_worker")]
    while todo:
        package, name = todo.pop()
        path = ROOTS[package] / f"{name}.py"
        if (package, name) in seen or not path.exists():
            continue
        seen.add((package, name))
        todo.extend(_package_imports(path, package))
    return [ROOTS[package] / f"{name}.py" for package, name in sorted(seen)]


def _is_logger(node) -> bool:
    """A logger by name: `logger`, `_logger`, `self.logger`, `cls.log`, or `logging.getLogger(...)`."""
    if isinstance(node, ast.Name):
        return "log" in node.id.lower()
    if isinstance(node, ast.Attribute):
        return "log" in node.attr.lower()
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "getLogger"


# log_relay replays records whose templates arrive in the reply; each entry is checked against TEMPLATES before it is
# logged, so its dynamic call is the one exception. Every other call must log a string literal.
DYNAMIC_REPLAY = {"log_relay.py"}


def _source_templates() -> set[str]:
    found = set()
    for path in worker_modules():
        if path.name in DYNAMIC_REPLAY:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in LOG_METHODS
                and _is_logger(node.func.value)
            ):
                # Logger.log(level, msg, ...) takes the message second; every other method takes it first.
                index = 1 if node.func.attr == "log" else 0
                message = node.args[index]
                assert isinstance(message, ast.Constant) and isinstance(message.value, str), f"{path.name}:{node.lineno}"
                found.add(message.value)
    return found


def test_the_worker_modules_are_the_closure_of_graph_worker():
    names = {path.stem for path in worker_modules()}
    assert {"graph_worker", "graph", "graph_mapping", "typed_choice", "jev_transport", "isolated_process",
            "reference_catalog"} <= names
    assert "log_catalog" in names  # it is imported by log_relay, which the worker uses


def test_the_catalogue_is_exactly_the_worker_log_templates():
    assert _source_templates() == TEMPLATES - {UNLISTED_TEMPLATE}


@pytest.mark.parametrize("value", ["Pa55w0rdSecretKeyABC", "Xk9mQ2vR7wLpZ3nT8bYc", "postgres://u:hunter2@db/x", "sk-abc", "p@ss", float("nan")])
def test_secret_shaped_and_unlisted_values_are_redacted(value):
    assert safe_argument(value) == REDACTED


@pytest.mark.parametrize("value", ["ValueError", "FileNotFoundError", "stdout", "budget", 3, 0.5, True, None])
def test_listed_classes_tokens_and_numbers_pass(value):
    assert safe_argument(value) == value


def test_every_listed_class_name_is_a_real_exception_class_name():
    import builtins
    import requests  # noqa: F401
    from mcp_transport.isolated_diagnostics import WorkerFailed  # noqa: F401

    known = {name for name in dir(builtins) if isinstance(getattr(builtins, name), type)}
    known |= {"WorkerFailed", "ValidationError", "PlanningCellLimitExceeded", "JSONDecodeError", "Timeout", "ConnectTimeout", "ReadTimeout",
              "HTTPError", "RequestException", "ConnectionError"}
    assert ERROR_TYPES <= known


def _record(template, args, name="semantic_mapping_adapter.graph_mapping"):
    return logging.getLogger(name).makeRecord(name, logging.WARNING, __file__, 1, template, tuple(args), None)


def test_collector_keeps_a_listed_template_and_redacts_its_arguments():
    collector = RecordCollector()
    collector.emit(_record("[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used", ["postgres://u:hunter2@db"]))
    assert collector.records[0]["args"] == [REDACTED]
    assert "hunter2" not in repr(collector.records)


def test_collector_replaces_an_unlisted_template_that_carries_a_secret():
    collector = RecordCollector()
    collector.emit(_record("failed: postgres://u:hunter2@db/x", []))
    assert collector.records[0]["template"] == UNLISTED_TEMPLATE
    assert "hunter2" not in repr(collector.records)


def test_collector_replaces_a_template_whose_arguments_do_not_fit():
    collector = RecordCollector()
    collector.emit(_record("[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used", []))
    assert collector.records[0]["template"] == UNLISTED_TEMPLATE


def test_replay_refuses_a_child_entry_with_an_argument_count_mismatch(caplog):
    entry = {
        "logger": "semantic_mapping_adapter.graph_mapping", "level": "WARNING",
        "template": "[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used", "args": [],
    }
    with caplog.at_level(logging.WARNING):
        assert replay([entry]) == 0
    assert "Logging error" not in caplog.text
    assert "malformed=1" in caplog.text


@pytest.mark.parametrize("field", ["level", "template"])
@pytest.mark.parametrize(
    "value",
    [[], {}, None, 0, True],
    ids=["list", "object", "null", "number", "bool"],
)
@pytest.mark.parametrize("delivery", ["reply", "stream"])
def test_invalid_field_does_not_prevent_the_next_record(caplog, field, value, delivery):
    valid = {
        "logger": "semantic_mapping_adapter.graph_mapping",
        "level": "WARNING",
        "template": "[SEMANTIC_MCP][MAPPING] scope=works no_reference=%d -- the catalog has no work in the unit",
        "args": [2],
    }
    entries = [{**valid, field: value}, valid]
    with caplog.at_level(logging.WARNING):
        if delivery == "reply":
            assert replay(entries) == 1
        else:
            frames = "".join("__log__=" + json.dumps(entry) + "\n" for entry in entries)
            StreamReplay().feed(frames.encode("utf-8"))
    relayed = [record for record in caplog.records if record.msg == valid["template"]]
    assert len(relayed) == 1
    assert relayed[0].args == (2,)
    assert "malformed=1" in caplog.text
    assert "Logging error" not in caplog.text
