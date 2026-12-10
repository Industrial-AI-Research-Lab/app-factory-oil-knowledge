"""Small async client for the local AppFactory graph-demo bootstrap API."""

from __future__ import annotations

from typing import Any

import httpx


class LocalDemoError(RuntimeError):
    """A failed local demo invariant."""


class LocalApiError(RuntimeError):
    """A local API failure that deliberately excludes request-sensitive data."""

    def __init__(self, method: str, path: str, status_code: int, safe_detail: str):
        self.method = method
        self.path = path
        self.status_code = status_code
        self.safe_detail = safe_detail
        super().__init__(f"{method} {path} failed ({status_code}): {safe_detail}")


class LocalAppFactoryApi:
    """HTTP calls used by the idempotent, local-only graph demo bootstrap."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )

    async def login(self, email: str, password: str) -> str:
        data = await self._request(
            "POST", "/api/auth/login", json={"email": email, "password": password}
        )
        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise LocalApiError(
                "POST", "/api/auth/login", 200, "response did not contain access token"
            )
        return token

    async def ensure_tenant(self, root_token: str, tenant_id: str, name: str) -> None:
        rows = await self._request("GET", "/api/tenants/", token=root_token)
        if any(_row_id(row) == tenant_id for row in _as_rows(rows)):
            return
        await self._request(
            "POST",
            "/api/tenants/",
            token=root_token,
            json={"id": tenant_id, "name": name},
        )

    async def ensure_tenant_admin(
        self, root_token: str, *, email: str, password: str, tenant_id: str
    ) -> None:
        rows = await self._request("GET", "/api/auth/users", token=root_token)
        for row in _as_rows(rows):
            if row.get("email") != email:
                continue
            if row.get("tenant_id") == tenant_id:
                if row.get("role") == "tenant_admin" and row.get("enabled") is True:
                    return
                raise LocalApiError(
                    "GET",
                    "/api/auth/users",
                    409,
                    "matching user is not an enabled tenant admin",
                )
            raise LocalApiError(
                "GET", "/api/auth/users", 409, "admin email belongs to another tenant"
            )
        await self._request(
            "POST",
            "/api/auth/users",
            token=root_token,
            json={
                "email": email,
                "name": "Graph Demo Admin",
                "password": password,
                "role": "tenant_admin",
                "tenant_id": tenant_id,
            },
        )

    async def import_cursor_json(self, token: str, cursor_text: str) -> dict:
        data = await self._request(
            "PUT",
            "/api/configurations/mcp-tools/mcp-servers/cursor-json",
            token=token,
            json={"cursor_json": cursor_text},
        )
        return _as_dict(data, "Cursor JSON import")

    async def list_mcp_tools(self, token: str) -> list[dict]:
        data = await self._request(
            "GET", "/api/configurations/mcp-tools/?enabled_only=true", token=token
        )
        return _as_rows(data)

    async def dry_run_bundle(
        self, root_token: str, bundle: dict, tenant_id: str
    ) -> dict:
        data = await self._request(
            "POST",
            "/api/admin/config-bundle/dry-run",
            token=root_token,
            json={"bundle": bundle, "target_tenant_id": tenant_id},
        )
        return _as_dict(data, "bundle dry-run")

    async def apply_bundle(self, root_token: str, bundle: dict, tenant_id: str) -> dict:
        data = await self._request(
            "POST",
            "/api/admin/config-bundle/apply",
            token=root_token,
            json={"bundle": bundle, "target_tenant_id": tenant_id},
        )
        return _as_dict(data, "bundle apply")

    async def create_project(
        self,
        token: str,
        *,
        prompt: str,
        workflow_id: str,
    ) -> str:
        data = await self._request(
            "POST",
            "/api/projects",
            token=token,
            json={
                "user_prompt": prompt,
                "approval_mode": "auto",
                "workflow_id": workflow_id,
            },
        )
        project = _as_dict(data, "project create")
        project_id = project.get("project_id")
        if not isinstance(project_id, str) or not project_id:
            raise LocalApiError(
                "POST", "/api/projects", 200, "response did not contain project_id"
            )
        return project_id

    async def get_project(self, token: str, project_id: str) -> dict:
        data = await self._request("GET", f"/api/projects/{project_id}", token=token)
        return _as_dict(data, "project read")

    async def get_messages(
        self, token: str, project_id: str, *, include_journal: bool = False
    ) -> list[dict]:
        data = await self._request(
            "GET",
            f"/api/projects/{project_id}/messages",
            token=token,
            params={"include_journal": str(include_journal).lower()},
        )
        payload = _as_dict(data, "project messages")
        return _as_rows(payload.get("messages"))

    async def export_bundle(self, root_token: str, tenant_id: str) -> dict:
        data = await self._request(
            "GET",
            "/api/admin/config-bundle/export",
            token=root_token,
            params={"tenant_id": tenant_id},
        )
        return _as_dict(data, "bundle export")

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else None
        response = await self._client.request(
            method, path, headers=headers, json=json, params=params
        )
        if not response.is_success:
            raise LocalApiError(
                method, path, response.status_code, "server returned an error"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise LocalApiError(
                method, path, response.status_code, "invalid JSON response"
            ) from exc


def require_successful_analyst_read(messages: list[dict]) -> str:
    successful_results = {
        data.get("tool_call_id")
        for message in messages
        if message.get("type") == "tool_result"
        and message.get("status") == "ok"
        and isinstance((data := message.get("data")), dict)
        and data.get("name") == "gp_query_graph_readonly"
    }
    for message in messages:
        data = message.get("data")
        if (
            message.get("type") == "tool_call"
            and isinstance(data, dict)
            and data.get("name") == "gp_query_graph_readonly"
            and data.get("workflow_node_id") == "graph_analyst"
            and data.get("tool_call_id") in successful_results
        ):
            return str(data["tool_call_id"])
    raise LocalDemoError("project has no successful analyst read-only MCP tool call")


def _as_rows(data: Any) -> list[dict]:
    if isinstance(data, list) and all(isinstance(row, dict) for row in data):
        return data
    raise LocalApiError("GET", "local response", 200, "response did not contain a list")


def _as_dict(data: Any, action: str) -> dict:
    if isinstance(data, dict):
        return data
    raise LocalApiError("POST", action, 200, "response did not contain an object")


def _row_id(row: dict) -> str | None:
    value = row.get("id", row.get("_id"))
    return value if isinstance(value, str) else None
