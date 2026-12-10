"""Run and independently verify the local ``graph_demo`` workflow twice."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from time import monotonic
from typing import Any, Callable, Mapping


_REPO_SRC = Path(__file__).resolve().parents[4] / "src"
if str(_REPO_SRC) not in sys.path:
    sys.path.insert(0, str(_REPO_SRC))

from bootstrap_graph_demo import (
    LocalDemoError,
    TENANT_ID,
    _preview_errors,
    _read_credentials,
    require_roundtrip_contents,
)
from local_api import LocalAppFactoryApi, require_successful_analyst_read
from local_mongo import load_required_context, require_analysis_report


logger = logging.getLogger(__name__)

PROJECT_PROMPT = "Build and analyze the local school-capacity knowledge graph."
WORKFLOW_ID = "graph_demo_pipeline"
ROUNDTRIP_TENANT_ID = "graph_demo_roundtrip"
GRAPH_NAME = "graph-demo-schools"
MCP_URL = "http://127.0.0.1:8080/"
POLL_SECONDS = 2
PROJECT_TIMEOUT_SECONDS = 180

DISTRICT_QUERY = """MATCH (s:School)-[:LOCATED_IN]->(d:District)
RETURN d.name AS district, sum(s.capacity) AS capacity, count(s) AS schools
ORDER BY district"""
SCHOOL_COUNT_QUERY = "MATCH (s:School) RETURN count(s) AS schools"
EXPECTED_DISTRICT_ROWS = [
    {"district": "North", "capacity": 1050, "schools": 2},
    {"district": "South", "capacity": 300, "schools": 1},
]
TERMINAL_ERROR_STATUSES = {"failed", "cancelled", "canceled", "stopped", "error"}


async def wait_project(
    api: LocalAppFactoryApi,
    token: str,
    project_id: str,
    *,
    timeout_seconds: float = PROJECT_TIMEOUT_SECONDS,
) -> dict:
    """Poll every two seconds until completion or a terminal failure/timeout."""
    deadline = monotonic() + timeout_seconds
    last_status = "not observed"
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        try:
            async with asyncio.timeout(remaining):
                project = await api.get_project(token, project_id)
        except TimeoutError:
            raise _project_timeout_error(
                project_id, timeout_seconds, last_status
            ) from None
        last_status = str(project.get("status") or "unknown")
        if last_status == "completed":
            logger.info("[GRAPH_DEMO] project_id=%s status=completed", project_id)
            return project
        if last_status in TERMINAL_ERROR_STATUSES:
            detail = _project_error_detail(project)
            raise LocalDemoError(
                f"project {project_id} entered terminal status {last_status}: {detail}"
            )
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(POLL_SECONDS, remaining))
    raise _project_timeout_error(project_id, timeout_seconds, last_status)


def _project_timeout_error(
    project_id: str, timeout_seconds: float, last_status: str
) -> LocalDemoError:
    return LocalDemoError(
        f"project {project_id} timed out after {timeout_seconds:g}s; "
        f"last status: {last_status}"
    )


def _project_error_detail(project: dict) -> str:
    metadata = project.get("metadata")
    candidates = [
        metadata.get("error") if isinstance(metadata, dict) else None,
        project.get("error"),
        project.get("reason"),
    ]
    return next((str(value)[:500] for value in candidates if value), "no error detail")


def mcp_rows(result: Any, label: str) -> list[dict]:
    """Extract query rows while honoring the SDK CallToolResult failure flag."""
    text = _mcp_text(result)
    if bool(getattr(result, "isError", False) or getattr(result, "is_error", False)):
        detail = text[:500] or "MCP tool returned isError=true"
        raise LocalDemoError(f"MCP {label} query failed: {detail}")
    payload = getattr(result, "structuredContent", None)
    if payload is None:
        payload = getattr(result, "structured_content", None)
    if payload is None and text:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LocalDemoError(f"MCP {label} response was not JSON") from exc
    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise LocalDemoError(f"MCP {label} response did not contain query rows")
    return rows


def _mcp_text(result: Any) -> str:
    parts = []
    for block in getattr(result, "content", None) or []:
        value = getattr(block, "text", None)
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts).strip()


def require_expected_district_rows(rows: list[dict]) -> list[dict]:
    if rows != EXPECTED_DISTRICT_ROWS:
        raise LocalDemoError(
            f"district totals mismatch: expected {EXPECTED_DISTRICT_ROWS}, got {rows}"
        )
    return rows


def require_school_count(count: Any) -> int:
    if count != 3:
        raise LocalDemoError(f"school count mismatch: expected 3, got {count}")
    return 3


async def verify_graph_via_mcp() -> tuple[list[dict], int]:
    """Query the official local MCP endpoint independently of AppFactory/LLM output."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(MCP_URL) as (read, write, _session_id):
        async with ClientSession(read, write) as session:
            await session.initialize()
            district_result = await session.call_tool(
                "query_graph_readonly",
                arguments={"graphName": GRAPH_NAME, "query": DISTRICT_QUERY},
            )
            district_rows = require_expected_district_rows(
                mcp_rows(district_result, "district totals")
            )
            count_result = await session.call_tool(
                "query_graph_readonly",
                arguments={"graphName": GRAPH_NAME, "query": SCHOOL_COUNT_QUERY},
            )
            count_rows = mcp_rows(count_result, "school count")
            count = count_rows[0].get("schools") if len(count_rows) == 1 else None
            school_count = require_school_count(count)
    logger.info(
        "[GRAPH_DEMO] graph=%s districts=%d schools=%d verified=true",
        GRAPH_NAME,
        len(district_rows),
        school_count,
    )
    return district_rows, school_count


async def run_demo(
    api: LocalAppFactoryApi,
    *,
    environ: Mapping[str, str] = os.environ,
    context_loader: Callable[..., Any] = load_required_context,
    graph_verifier: Callable[..., Any] = verify_graph_via_mcp,
    output_dir: Path | None = None,
) -> dict:
    """Run twice, verify persistence/MCP state, and dry-run the exported bundle."""
    credentials = _read_credentials(environ)
    root_token = await api.login(
        credentials["AppFactory_ROOT_EMAIL"], credentials["AppFactory_ROOT_PASSWORD"]
    )
    tenant_token = await api.login(
        credentials["GRAPH_DEMO_EMAIL"], credentials["GRAPH_DEMO_PASSWORD"]
    )

    project_ids = []
    contexts = []
    for run_number in (1, 2):
        project_id = await api.create_project(
            tenant_token,
            prompt=PROJECT_PROMPT,
            workflow_id=WORKFLOW_ID,
        )
        logger.info(
            "[GRAPH_DEMO] run=%d project_id=%s status=started", run_number, project_id
        )
        await wait_project(api, tenant_token, project_id)
        require_successful_analyst_read(
            await api.get_messages(tenant_token, project_id, include_journal=True)
        )
        contexts.append(await context_loader(project_id, environ=environ))
        project_ids.append(project_id)

    district_rows, school_count = await graph_verifier()
    for context in contexts:
        custom_context = context.get("custom_context")
        report = (
            custom_context.get("graph_analysis_report")
            if isinstance(custom_context, dict)
            else None
        )
        require_analysis_report(report, district_rows)
    bundle = await api.export_bundle(root_token, TENANT_ID)
    bundle_path = _save_bundle(bundle, output_dir)
    await api.ensure_tenant(root_token, ROUNDTRIP_TENANT_ID, "Graph Demo Roundtrip")
    preview = await api.dry_run_bundle(root_token, bundle, ROUNDTRIP_TENANT_ID)
    errors = _preview_errors(preview)
    if errors:
        raise LocalDemoError(
            f"round-trip bundle dry-run contains errors: {', '.join(errors)}"
        )
    roundtrip_counts = require_roundtrip_contents(preview)
    logger.info(
        "[GRAPH_DEMO] tenant=%s roundtrip_tenant=%s bundle_path=%s "
        "dry_run_errors=0 agents=%d workflows=%d",
        TENANT_ID,
        ROUNDTRIP_TENANT_ID,
        bundle_path,
        roundtrip_counts["agents"],
        roundtrip_counts["workflows"],
    )
    return {
        "project_ids": project_ids,
        "district_rows": district_rows,
        "school_count": school_count,
        "bundle_path": str(bundle_path),
        "roundtrip_preview": preview,
    }


def _save_bundle(bundle: dict, output_dir: Path | None) -> Path:
    directory = output_dir or Path(tempfile.gettempdir()) / "AppFactory-graph-demo"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "graph-demo-export.json"
    path.write_text(json.dumps(bundle, indent=2, sort_keys=True), encoding="utf-8")
    return path


async def _main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s | %(message)s"
    )
    api = LocalAppFactoryApi("http://127.0.0.1:8010")
    try:
        result = await run_demo(api)
    finally:
        await api.close()
    print(f"Completed project IDs: {', '.join(result['project_ids'])}")
    print(f"Verified district totals: {result['district_rows']}")
    print(f"Verified school count: {result['school_count']}")
    print(f"Exported bundle: {result['bundle_path']}")


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
