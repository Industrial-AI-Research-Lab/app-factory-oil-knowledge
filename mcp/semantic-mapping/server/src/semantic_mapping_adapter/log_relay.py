"""Relay of a worker's log records to the supervising process, closed against leaks.

A worker runs with `python -I`; its handler streams records as JSON frames on stderr before the final reply, or
returns them in the reply when streaming is disabled. The supervisor replays them on its own loggers.
A record keeps its message only when its template is one of the
adapter's own templates (`log_catalog.TEMPLATES`, enforced by a test that scans the source), and each argument is a
number, a boolean, None, a token from `TOKENS`, or a class name from `log_catalog.ERROR_TYPES`. Everything else is
replaced: a template outside the catalogue becomes UNLISTED_TEMPLATE, an argument becomes `<redacted>`.
Both checks run on the worker side and again on the supervisor side, because the reply is data from a child process.
"""

import logging
import math
import json

from .log_catalog import ERROR_TYPES, TEMPLATES, UNLISTED_TEMPLATE

LOGGER_PREFIX = ("semantic_mapping_adapter.", "mcp_transport.")
MAX_RECORDS = 200
REDACTED = "<redacted>"
TOKENS = frozenset({
    "stdout", "stderr",                                  # pipe names
    "budget", "transport", "http", "malformed",          # Jev failure reasons
    "request", "body", "decode",                         # bounded transport stages
})
_LEVELS = {"INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}
_logger = logging.getLogger(__name__)


def safe_argument(value):
    """The value itself when it is structurally safe to relay, otherwise REDACTED."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else REDACTED
    if isinstance(value, str) and (value in TOKENS or value in ERROR_TYPES):
        return value
    return REDACTED


def _fills(template: str, args: list) -> bool:
    """True when the template takes exactly these arguments (a mismatch would fail when the record is formatted)."""
    try:
        template % tuple(args)
    except (TypeError, ValueError):
        return False
    return True


class RecordCollector(logging.Handler):
    """Collects `semantic_mapping_adapter.*` records at INFO and above; counts what the relay limit drops."""

    def __init__(self, stream=None):
        super().__init__(logging.INFO)
        self.records: list[dict] = []
        self.dropped = 0
        self.stream = stream

    def emit(self, record):
        if not record.name.startswith(LOGGER_PREFIX) or record.levelname not in _LEVELS:
            return
        if len(self.records) >= MAX_RECORDS:
            self.dropped += 1
            return
        template = record.msg if isinstance(record.msg, str) else None
        args = [safe_argument(value) for value in record.args] if isinstance(record.args, tuple) else []
        if template not in TEMPLATES or not _fills(template, args):
            template, args = UNLISTED_TEMPLATE, []
        entry = {"logger": record.name, "level": record.levelname, "template": template, "args": args}
        self.records.append(entry)
        if self.stream is not None:
            self.stream.write("__log__=" + json.dumps(entry, ensure_ascii=True) + "\n")
            self.stream.flush()


def _valid_entry(entry) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("logger"), str)
        and entry["logger"].startswith(LOGGER_PREFIX)
        and isinstance(entry.get("level"), str)
        and entry.get("level") in _LEVELS
        and isinstance(entry.get("template"), str)
        and entry.get("template") in TEMPLATES
        and isinstance(entry.get("args"), list)
    )


def replay(entries, dropped: int = 0) -> int:
    """Emit collected records on the supervisor's loggers; returns how many were emitted.

    The reply is data from a child process: each entry is checked again (logger, level, template, argument count),
    and anything that fails is counted and logged, never emitted.
    """
    if not isinstance(entries, list):
        _logger.warning(
            "[SEMANTIC_GRAPH][WORKER] relayed=0 reason=log_records_not_a_list dropped=%d -- worker log records lost",
            dropped,
        )
        return 0
    emitted = malformed = 0
    for entry in entries:
        if not _valid_entry(entry):
            malformed += 1
            continue
        args = [safe_argument(value) for value in entry["args"]]
        if not _fills(entry["template"], args):
            malformed += 1
            continue
        logging.getLogger(entry["logger"]).log(_LEVELS[entry["level"]], entry["template"], *args)
        emitted += 1
    if malformed or dropped:
        _logger.warning(
            "[SEMANTIC_GRAPH][WORKER] relayed=%d malformed=%d dropped=%d -- worker log records not all relayed",
            emitted,
            malformed,
            dropped,
        )
    return emitted


class StreamReplay:
    """Replay complete, validated JSON frames as they arrive, including before a worker crashes."""

    def __init__(self):
        self.pending = bytearray()

    def feed(self, chunk: bytes):
        self.pending.extend(chunk)
        while b"\n" in self.pending:
            line, _, tail = self.pending.partition(b"\n")
            self.pending[:] = tail
            if not line.startswith(b"__log__="):
                continue
            try:
                entry = json.loads(line[len(b"__log__="):])
            except (ValueError, UnicodeError):
                entry = None
            replay([entry])
