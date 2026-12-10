"""Idempotently prepare the local ``graph_demo`` AppFactory tenant."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Mapping

from local_api import LocalDemoError, LocalAppFactoryApi


TENANT_ID = "graph_demo"
EXPECTED_MCP_PUBLIC_IDS = {
    "graph-poc.query_graph",
    "graph-poc.query_graph_readonly",
    "graph-poc.list_graphs",
    "graph-poc.delete_graph",
    "graph-poc.get_graph_schema",
    "graph-poc.get_node_schema",
    "graph-poc.get_relationship_schema",
}
REQUIRED_CREDENTIALS = (
    "AppFactory_ROOT_EMAIL",
    "AppFactory_ROOT_PASSWORD",
    "GRAPH_DEMO_EMAIL",
    "GRAPH_DEMO_PASSWORD",
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
ROUNDTRIP_ITEM_IDS = {
    "agents": {"graph_demo_writer", "graph_demo_analyst"},
    "workflows": {"graph_demo_pipeline"},
    "a2a_servers": set(),
    "run_configurations": set(),
    "tools": set(),
}


async def run_bootstrap(
    api: LocalAppFactoryApi,
    *,
    environ: Mapping[str, str] = os.environ,
    cursor_path: Path = CONFIG_DIR / "falkordb-mcp.cursor.json",
    bundle_path: Path = CONFIG_DIR / "graph-demo-bundle.json",
) -> dict:
    credentials = _read_credentials(environ)
    cursor_text = _read_cursor_json(cursor_path)
    bundle = _read_bundle(bundle_path)

    root_token = await api.login(
        credentials["AppFactory_ROOT_EMAIL"], credentials["AppFactory_ROOT_PASSWORD"]
    )
    await api.ensure_tenant(root_token, TENANT_ID, "Graph Demo")
    await api.ensure_tenant_admin(
        root_token,
        email=credentials["GRAPH_DEMO_EMAIL"],
        password=credentials["GRAPH_DEMO_PASSWORD"],
        tenant_id=TENANT_ID,
    )
    tenant_token = await api.login(
        credentials["GRAPH_DEMO_EMAIL"], credentials["GRAPH_DEMO_PASSWORD"]
    )
    await api.import_cursor_json(tenant_token, cursor_text)
    public_ids = require_expected_mcp_tools(await api.list_mcp_tools(tenant_token))
    preview, applied = await apply_bundle_after_clean_preview(api, root_token, bundle, TENANT_ID)

    print(f"MCP public IDs ({len(public_ids)}): {', '.join(sorted(public_ids))}")
    print(f"Bundle dry-run item counts: {_format_item_counts(preview)}")
    print(f"Bundle apply item counts: {_format_item_counts(applied)}")
    return {"mcp_public_ids": public_ids, "preview": preview, "applied": applied}


def require_expected_mcp_tools(rows: list[dict]) -> set[str]:
    public_ids = {_public_id(row) for row in rows}
    missing = EXPECTED_MCP_PUBLIC_IDS - public_ids
    unexpected = public_ids - EXPECTED_MCP_PUBLIC_IDS
    if missing or unexpected:
        details = []
        if missing:
            details.append(f"missing MCP tools: {', '.join(sorted(missing))}")
        if unexpected:
            details.append(f"unexpected MCP tools: {', '.join(sorted(unexpected))}")
        raise LocalDemoError("; ".join(details))
    return public_ids


async def apply_bundle_after_clean_preview(
    api: LocalAppFactoryApi, root_token: str, bundle: dict, tenant_id: str
) -> tuple[dict, dict]:
    preview = await api.dry_run_bundle(root_token, bundle, tenant_id)
    errors = _preview_errors(preview)
    if errors:
        raise LocalDemoError(f"bundle dry-run contains errors: {', '.join(errors)}")
    return preview, await api.apply_bundle(root_token, bundle, tenant_id)


def _read_credentials(environ: Mapping[str, str]) -> dict[str, str]:
    missing = [name for name in REQUIRED_CREDENTIALS if not environ.get(name, "").strip()]
    if missing:
        raise LocalDemoError(f"missing required environment variables: {', '.join(missing)}")
    return {name: environ[name] for name in REQUIRED_CREDENTIALS}


def _read_cursor_json(path: Path) -> str:
    try:
        cursor_text = path.read_text(encoding="utf-8")
        parsed = json.loads(cursor_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise LocalDemoError(f"invalid Cursor JSON asset: {path.name}") from exc
    if not isinstance(parsed, dict):
        raise LocalDemoError(f"invalid Cursor JSON asset: {path.name}")
    return cursor_text


def _read_bundle(path: Path) -> dict:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LocalDemoError(f"invalid bundle asset: {path.name}") from exc
    if not isinstance(parsed, dict):
        raise LocalDemoError(f"invalid bundle asset: {path.name}")
    return parsed


def _public_id(row: dict) -> str:
    if isinstance(row.get("public_id"), str):
        return row["public_id"]
    server = str(row.get("mcp_server") or "")
    rpc_name = str(row.get("rpc_name") or "")
    return f"{server}.{rpc_name}"


def _preview_errors(preview: dict) -> list[str]:
    errors = []
    for kind, rows in preview.get("items", {}).items():
        if not isinstance(rows, list):
            continue
        errors.extend(
            f"{kind}: {row.get('error') or 'unknown error'}"
            for row in rows
            if isinstance(row, dict) and row.get("action") == "error"
        )
    return errors


def require_roundtrip_contents(preview: dict) -> dict[str, int]:
    items = preview.get("items")
    actual_ids = {}
    if isinstance(items, dict):
        for kind in ROUNDTRIP_ITEM_IDS:
            rows = items.get(kind, [])
            actual_ids[kind] = (
                [row.get("_id") for row in rows if isinstance(row, dict)]
                if isinstance(rows, list)
                else None
            )
        unexpected = {
            kind: rows
            for kind, rows in items.items()
            if kind not in ROUNDTRIP_ITEM_IDS and rows
        }
    else:
        unexpected = {}

    matches = isinstance(items, dict) and not unexpected
    for kind, expected_ids in ROUNDTRIP_ITEM_IDS.items():
        ids = actual_ids.get(kind)
        matches = matches and isinstance(ids, list)
        matches = (
            matches
            and len(ids) == len(expected_ids)
            and set(ids) == expected_ids
        )
    if not matches:
        raise LocalDemoError(
            "round-trip bundle contents mismatch: "
            f"expected IDs {ROUNDTRIP_ITEM_IDS}, got {actual_ids}"
        )
    return {
        "agents": len(actual_ids["agents"]),
        "workflows": len(actual_ids["workflows"]),
    }


def _format_item_counts(result: dict) -> str:
    items = result.get("items", {})
    if not isinstance(items, dict):
        return "0"
    return ", ".join(
        f"{kind}={len(rows) if isinstance(rows, list) else 0}"
        for kind, rows in sorted(items.items())
    ) or "0"


async def _main() -> None:
    api = LocalAppFactoryApi("http://127.0.0.1:8010")
    try:
        await run_bootstrap(api)
    finally:
        await api.close()


if __name__ == "__main__":
    asyncio.run(_main())
