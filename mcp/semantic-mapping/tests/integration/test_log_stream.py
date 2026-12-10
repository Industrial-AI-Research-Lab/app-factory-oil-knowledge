"""A malformed log frame must not stop the real supervisor's stderr reader."""

import json
import logging
import textwrap
import time
from pathlib import Path

import pytest
from mcp_transport.isolated_process import run_isolated
from semantic_mapping_adapter import log_relay
from semantic_mapping_adapter.log_relay import StreamReplay

SRC = Path(log_relay.__file__).resolve().parents[1]
TEMPLATE = "[SEMANTIC_MCP][MAPPING] scope=works no_reference=%d -- the catalog has no work in the unit"


@pytest.mark.parametrize("field", ["level", "template"])
@pytest.mark.parametrize("value", [[], {}], ids=["list", "object"])
def test_bad_frame_does_not_lose_later_logs_or_result(tmp_path, caplog, field, value):
    malformed = {
        "logger": "semantic_mapping_adapter.graph_mapping",
        "level": "WARNING",
        "template": TEMPLATE,
        "args": [1],
        field: value,
    }
    worker = tmp_path / "log_worker.py"
    worker.write_text(
        textwrap.dedent(f"""
            import json
            import logging
            import sys

            sys.path.insert(0, {str(SRC)!r})
            from semantic_mapping_adapter.log_relay import RecordCollector

            json.loads(sys.stdin.buffer.read())
            root = logging.getLogger()
            root.setLevel(logging.INFO)
            root.addHandler(RecordCollector(stream=sys.stderr))
            sys.stderr.write("__log__=" + json.dumps({malformed!r}) + "\\n")
            sys.stderr.flush()
            logging.getLogger("semantic_mapping_adapter.graph_mapping").warning(
                {TEMPLATE!r}, 1
            )
            sys.stdout.buffer.write(b'{{"ok": true}}')
            sys.stdout.buffer.flush()
            """),
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING):
        output = run_isolated(
            worker,
            {},
            time.monotonic() + 10,
            1_000_000,
            on_stderr=StreamReplay().feed,
        )
    assert json.loads(output) == {"ok": True}
    relayed = [record for record in caplog.records if record.msg == TEMPLATE]
    assert len(relayed) == 1
    assert relayed[0].args == (1,)
    assert "malformed=1" in caplog.text
