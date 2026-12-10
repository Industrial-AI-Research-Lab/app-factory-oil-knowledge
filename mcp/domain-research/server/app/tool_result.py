"""A ToolFailure becomes the structured ``{"status": "error", "error": {...}}``
answer; any other exception is a defect and is left to FastMCP's error path."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from dataclasses import asdict, is_dataclass
from typing import Any

from pydantic import BaseModel

from .errors import ToolFailure

logger = logging.getLogger(__name__)


def failure_answer(
    failure: ToolFailure, request_id: str | None = None
) -> dict[str, Any]:
    answer = failure.as_result()
    return answer if request_id is None else {**answer, "request_id": request_id}


async def tool_result(
    call: Awaitable[Any], *, request_id: str | None = None
) -> dict[str, Any]:
    try:
        value = await call
    except ToolFailure as exc:
        return failure_answer(exc, request_id)
    if isinstance(value, BaseModel):
        answer = value.model_dump(mode="json")
    elif is_dataclass(value):
        answer = {"status": "ok", **asdict(value)}
    else:
        answer = dict(value)
    return answer if request_id is None else {"request_id": request_id, **answer}


def log_outcome(
    tag: str,
    result: dict[str, Any],
    success: str | None = None,
    operation: str | None = None,
    **fields: Any,
) -> None:
    lead = "".join(
        f"{key}={value} "
        for key, value in (
            ("request_id", result.get("request_id")),
            ("operation", operation),
        )
        if value is not None
    )
    if result["status"] == "error":
        logger.warning("[%s] %scode=%s — rejected", tag, lead, result["error"]["code"])
        return
    if success is None:
        return
    rendered = " ".join(f"{key}={value}" for key, value in fields.items())
    logger.info("[%s] %s%s — %s", tag, lead, rendered, success)
