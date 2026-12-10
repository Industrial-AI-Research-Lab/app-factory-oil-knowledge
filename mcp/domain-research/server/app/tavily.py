from __future__ import annotations

import logging
import time
from typing import NoReturn

import httpx

from .config import Settings
from .errors import ToolFailure
from .models import WebSearchFilters, WebSearchRequest, WebSearchResponse
from .tavily_response import ProviderResponse, provider_rows
from .tavily_transport import tavily_post

logger = logging.getLogger(__name__)


def _duration_ms(started_at: float) -> int:
    return int((time.monotonic() - started_at) * 1_000)


def _raise_invalid_response(request_id: str, started_at: float) -> NoReturn:
    logger.warning(
        "[WEB_SEARCH] request_id=%s provider=tavily duration_ms=%d "
        "code=PROVIDER_RESPONSE_INVALID — provider response is invalid",
        request_id,
        _duration_ms(started_at),
    )
    raise ToolFailure(
        "PROVIDER_RESPONSE_INVALID",
        "Search provider returned an invalid response",
    )


class TavilyClient:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self._settings = settings
        self._client = client

    async def search(
        self,
        request: WebSearchRequest,
        *,
        request_id: str,
    ) -> WebSearchResponse:
        started_at = time.monotonic()
        payload = request.model_dump(mode="json")
        payload["query"] = request.provider_query()
        payload["include_raw_content"] = False
        # Discovery applies the date window itself, so it can keep undated rows
        # and count the out-of-window ones the provider would silently drop.
        payload["filter_by_published_date"] = False
        logger.info(
            "[WEB_SEARCH] request_id=%s provider=tavily topic=%s max_results=%d "
            "— provider request started",
            request_id,
            request.topic,
            request.max_results,
        )
        response_payload = await tavily_post(
            self._client,
            f"{self._settings.tavily_base_url}/search",
            api_key=self._settings.tavily_api_key,
            json=payload,
            max_bytes=self._settings.max_search_response_bytes,
            timeout_seconds=self._settings.request_timeout_seconds,
            tag="WEB_SEARCH",
            request_id=request_id,
            provider="Search provider",
        )
        try:
            provider = ProviderResponse.model_validate_json(response_payload)
        except (TypeError, ValueError):
            _raise_invalid_response(request_id, started_at)

        results, skipped = provider_rows(provider, request)
        if provider.results and skipped == len(provider.results):
            _raise_invalid_response(request_id, started_at)
        if skipped:
            logger.warning(
                "[WEB_SEARCH] request_id=%s provider=tavily skipped=%d "
                "— malformed provider rows dropped",
                request_id,
                skipped,
            )

        provider_request_id = provider.request_id
        logger.info(
            "[WEB_SEARCH] request_id=%s provider=tavily provider_request_id=%s "
            "provider_status=200 duration_ms=%d result_count=%d "
            "— provider request completed",
            request_id,
            provider_request_id or "-",
            _duration_ms(started_at),
            len(results),
        )
        return WebSearchResponse(
            request_id=request_id,
            provider_request_id=provider_request_id,
            filters=WebSearchFilters(
                topic=request.topic,
                start_date=request.start_date,
                end_date=request.end_date,
                include_domains=request.include_domains,
                exclude_domains=request.exclude_domains,
                exact_match=request.exact_match,
                search_depth=request.search_depth,
                max_results=request.max_results,
            ),
            results=results,
        )
