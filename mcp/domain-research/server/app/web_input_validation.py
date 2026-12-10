"""Validates raw tool arguments before FastMCP's typed parsing, so a rejected
input comes back as the structured error with its own code instead of
FastMCP's free-text isError answer."""

from __future__ import annotations

import logging
from uuid import uuid4

from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import ValidationError

from .errors import ToolFailure, input_failure
from .fact_models import parse_facts
from .news.research_models import validate_news_research_inputs
from .snapshot_quotes import SignQuotesRequest
from .tool_result import failure_answer
from .web_discovery_request import DiscoveryRequest, planned_searches
from .web_snapshot import SnapshotRequest
from .web_source_requests import ReadWebFragmentsRequest

logger = logging.getLogger(__name__)


class InputValidationMiddleware(Middleware):
    async def on_call_tool(self, context: MiddlewareContext, call_next) -> ToolResult:
        validators = {
            "discover_web_sources": (
                lambda arguments: planned_searches(
                    DiscoveryRequest.model_validate(arguments)
                ),
                "WEB_DISCOVERY",
                "Invalid discovery request",
            ),
            "snapshot_web_sources": (
                lambda arguments: SnapshotRequest(**arguments),
                "WEB_SNAPSHOT",
                "Invalid snapshot request",
            ),
            "read_web_snapshot": (
                lambda arguments: ReadWebFragmentsRequest(**arguments),
                "WEB_EXTRACT",
                "Invalid snapshot read request",
            ),
            "sign_snapshot_quotes": (
                lambda arguments: SignQuotesRequest(**arguments),
                "WEB_SNAPSHOT",
                "Invalid quote signing request",
            ),
            "finalize_news_research": (
                lambda arguments: validate_news_research_inputs(
                    arguments.get("brief"),
                    arguments.get("decisions"),
                    arguments.get("critique"),
                    arguments.get("screening"),
                ),
                "NEWS_FINALIZE",
                "Invalid news research finalization request",
            ),
            "validate_fact_batch": (
                lambda arguments: parse_facts(arguments.get("facts")),
                "FACT_BATCH",
                "Invalid fact batch",
            ),
        }
        validation = validators.get(context.message.name)
        if validation is None:
            return await call_next(context)
        validator, tag, message = validation
        request_id = uuid4().hex
        arguments = dict(context.message.arguments or {})
        try:
            validator(arguments)
        except ToolFailure as failure:
            logger.warning(
                "[%s] request_id=%s code=%s path=%s — tool input was rejected",
                tag,
                request_id,
                failure.code,
                failure.path or "-",
            )
            return ToolResult(structured_content=failure_answer(failure, request_id))
        except (TypeError, ValidationError) as error:
            failure = (
                input_failure(error)
                if isinstance(error, ValidationError)
                else ToolFailure("INPUT_INVALID", message)
            )
            logger.warning(
                "[%s] request_id=%s code=INPUT_INVALID path=%s — tool input is invalid",
                tag,
                request_id,
                failure.path or "-",
            )
            return ToolResult(structured_content=failure_answer(failure, request_id))
        return await call_next(context)
