import asyncio
import json

import httpx
import pytest
from discovery_test_support import TEXTS, plan, row, settings

from app.errors import ToolFailure
from app.web_discovery import DiscoveryRequest, discover_web_sources_impl


class HangingTransport:
    def __init__(self, hanging):
        self.hanging = set(hanging)
        self.hung = asyncio.Event()
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    async def _handle(self, request):
        query = json.loads(request.content)["query"]
        if query in self.hanging:
            self.hung.set()
            await asyncio.Event().wait()
        return httpx.Response(
            200, json={"results": [row(f"https://x.test/{query.replace(' ', '-')}")]}
        )


async def discover_with(hanging, **limits):
    transport = HangingTransport(hanging)
    async with transport.client:
        return await discover_web_sources_impl(
            DiscoveryRequest(plan=plan(TEXTS)),
            transport.client,
            settings=settings(**limits),
            request_id="disc-1",
        )


def failures(result):
    return {item.id: item.failed for item in result.stats.queries}


@pytest.mark.asyncio
async def test_one_hanging_query_times_out_alone():
    result = await discover_with(
        ["query 2"], query_timeout_seconds=0.1, discovery_budget_seconds=30
    )
    assert failures(result) == {
        "q01": None,
        "q02": "PROVIDER_TIMEOUT",
        "q03": None,
        "q04": None,
        "q05": None,
        "q06": None,
    }
    assert len(result.candidates) == 5


@pytest.mark.asyncio
async def test_exhausted_budget_returns_finished_queries_and_marks_the_rest():
    result = await discover_with(
        ["query 5", "query 6"], query_timeout_seconds=30, discovery_budget_seconds=0.2
    )
    assert failures(result) == {
        "q01": None,
        "q02": None,
        "q03": None,
        "q04": None,
        "q05": "BUDGET_EXCEEDED",
        "q06": "BUDGET_EXCEEDED",
    }
    assert result.stats.returned == 4


@pytest.mark.asyncio
async def test_budget_exhausted_before_any_query_finishes_fails_the_discovery():
    with pytest.raises(ToolFailure) as caught:
        await discover_with(
            TEXTS[:4], query_timeout_seconds=30, discovery_budget_seconds=0.2
        )
    assert caught.value.code == "PROVIDER_FAILED"
    assert caught.value.detail == "BUDGET_EXCEEDED"


class SlowToCloseTransport(HangingTransport):
    def __init__(self, hanging):
        super().__init__(hanging)
        self.entered = 0
        self.closed = 0

    async def _handle(self, request):
        self.entered += 1
        try:
            return await super()._handle(request)
        finally:
            await asyncio.sleep(0)
            self.closed += 1


@pytest.mark.asyncio
async def test_cancelled_discovery_returns_only_after_its_searches_wound_down():
    transport = SlowToCloseTransport(TEXTS)
    async with transport.client:
        discovery = asyncio.create_task(
            discover_web_sources_impl(
                DiscoveryRequest(plan=plan(TEXTS)),
                transport.client,
                settings=settings(discovery_budget_seconds=30),
                request_id="disc-1",
            )
        )
        await transport.hung.wait()
        discovery.cancel()
        with pytest.raises(asyncio.CancelledError):
            await discovery
        assert transport.entered > 0
        assert transport.closed == transport.entered
