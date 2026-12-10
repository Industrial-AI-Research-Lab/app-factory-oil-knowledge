"""Mapping inside one supervised process. All dependencies stay in the same process group.

The reply is one JSON document on stdout (UTF-8). The worker installs a safe log handler: with `stream_logs`,
it sends JSON frames on stderr as they arrive; otherwise it returns `log_records` for the supervisor to replay.
"""

import json
import logging
import sys
from functools import partial
from pathlib import Path


def main():
    request = json.loads(sys.stdin.buffer.read())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from semantic_mapping_adapter.config import RuntimeSettings
    from semantic_mapping_adapter.graph import map_project_graph
    from semantic_mapping_adapter.graph_csv import PlanningCellLimitExceeded
    from semantic_mapping_adapter.log_relay import RecordCollector
    from semantic_mapping_adapter.jev_transport import post

    streaming = request.get("stream_logs", False)
    collector = RecordCollector(stream=sys.stderr if streaming else None)
    root = logging.getLogger()
    previous_level = root.level
    root.addHandler(collector)
    root.setLevel(logging.INFO)
    settings = RuntimeSettings(**request["settings"])
    try:
        # The supervisor's own deadline is later than this one: the result must still reach it.
        result = map_project_graph(
            request["project"],
            settings,
            deadline=request.get("choice_deadline", request.get("deadline")),
            choice_post=partial(post, new_session=False),
        )
        response = {"result": result.model_dump(mode="json")}
    except PlanningCellLimitExceeded:
        logging.getLogger("semantic_mapping_adapter.graph").warning("planning cell limit exceeded")
        response = {"error": "limit"}
    except Exception as exc:  # noqa: BLE001 - the reply carries no message; the class goes to the relayed log
        logging.getLogger("semantic_mapping_adapter.graph").error(
            "[SEMANTIC_MCP][MAPPING] op=worker error_type=%s -- mapping failed", type(exc).__name__
        )
        response = {"error": "mapping"}
    finally:
        root.removeHandler(collector)
        root.setLevel(previous_level)
    response["log_records"] = [] if streaming else collector.records
    response["log_dropped"] = collector.dropped
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
