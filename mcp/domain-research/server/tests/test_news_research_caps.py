import hashlib
import json

import httpx
import pytest
from fastmcp import Client
from news_test_support import approved_brief
from test_finalize_news_research import plan

from app.errors import ToolFailure
from app.news.research_result import finalize_news_research_impl
from app.query_plan import query_plan_sha256
from app.server import mcp
from app.web_source_receipts import issue_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"


def source(number):
    url = f"https://source.test/{number}"
    return {
        "source_id": hashlib.sha256(url.encode()).hexdigest(),
        "url": url,
        "title": f"Report {number}",
        "published_date": "2026-09-10",
        "text": f"Trial {number} improved oil recovery at site {number}.",
        "matched_query_ids": ["q01"],
    }


def broad_bundle(count):
    bundle = {
        "schema_version": 1,
        "created_at": "2026-09-17T10:00:00+00:00",
        "query": "polymer flooding",
        "sources": [source(n) for n in range(count)],
        "failures": [],
        "query_plan_sha256": query_plan_sha256(plan()),
        "discovery_request_id": "disc-1",
        "discovery_stats": {
            "raw_rows": count,
            "unique_rows": count,
            "dropped_out_of_window": 0,
            "returned": count,
            "queries": [
                {"id": "q01", "rows": count, "new_rows": count, "failed": None}
            ],
        },
    }
    return json.dumps(
        bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def decisions(count, included):
    publications = []
    events = []
    for number in range(count):
        item = source(number)
        include = number < included
        publications.append(
            {
                "source_id": item["source_id"],
                "decision": "include" if include else "exclude",
                "reason": "Описывает испытание" if include else "Вне темы",
                "categories": ["polymer-flooding"],
                "evidence": [{"quote": "improved oil recovery"}] if include else [],
                "limitations": [],
            }
        )
        if include:
            events.append(
                {
                    "event_id": f"event-{number}",
                    "description": f"Испытание {number}",
                    "technology": "Polymer flooding",
                    "task": "Improve oil recovery",
                    "object": None,
                    "time": "2026-09",
                    "evidence_level": "field",
                    "categories": ["polymer-flooding"],
                    "limitations": [],
                    "source_ids": [item["source_id"]],
                    "evidence": [
                        {
                            "source_id": item["source_id"],
                            "quote": "improved oil recovery",
                        }
                    ],
                    "merge_reason": "Единственный источник",
                }
            )
    return {"publications": publications, "events": events}


class Transport:
    def __init__(self, bundle):
        self.bundle = bundle
        self.requests = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request):
        self.requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=self.bundle)
        return httpx.Response(200)

    async def finalize(self, decisions_value):
        checksum = hashlib.sha256(self.bundle).hexdigest()
        async with self.client:
            return await finalize_news_research_impl(
                brief={**approved_brief(), "query_plan": plan()},
                decisions=decisions_value,
                critique={"correction_cycle": 0, "notes": []},
                source_bundle_url="https://objects.test/source-bundle",
                expected_bundle_sha256=checksum,
                bundle_receipt=issue_bundle_receipt(checksum, KEY),
                upload_url="https://objects.test/news-result",
                client=self.client,
                bundle_receipt_key=KEY,
            )


@pytest.mark.asyncio
async def test_research_finalizer_accepts_one_hundred_sixty_decisions():
    transport = Transport(broad_bundle(160))
    result = await transport.finalize(decisions(160, 30))
    assert (result.publication_count, result.event_count) == (30, 30)
    stored = json.loads(
        next(r.content for r in transport.requests if r.method == "PUT")
    )
    assert len(stored["publications"]) == 160


@pytest.mark.asyncio
async def test_research_finalizer_accepts_one_hundred_events():
    transport = Transport(broad_bundle(100))
    result = await transport.finalize(decisions(100, 100))
    assert result.event_count == 100


@pytest.mark.asyncio
async def test_research_finalizer_rejects_161_decisions_before_download():
    transport = Transport(broad_bundle(161))
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions(161, 1))
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.publications",
    )
    assert transport.requests == []


@pytest.mark.asyncio
async def test_research_finalizer_rejects_101_events_before_download():
    transport = Transport(broad_bundle(101))
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions(101, 101))
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.events",
    )
    assert transport.requests == []


def _resolved(schema, value):
    reference = value.get("$ref")
    return schema["$defs"][reference.rsplit("/", 1)[-1]] if reference else value


async def _caps(tool_name):
    async with Client(mcp) as client:
        tools = await client.list_tools()
    schema = next(t for t in tools if t.name == tool_name).inputSchema
    decisions_schema = _resolved(schema, schema["properties"]["decisions"])
    critique = _resolved(schema, schema["properties"]["critique"])
    return {
        "publications": decisions_schema["properties"]["publications"]["maxItems"],
        "events": decisions_schema["properties"]["events"]["maxItems"],
        "reviewed_events": critique["properties"]["reviewed_events"]["maxItems"],
        "date_assessments": critique["properties"]["date_assessments"]["maxItems"],
    }


@pytest.mark.asyncio
async def test_research_finalizer_advertises_wider_caps():
    assert await _caps("finalize_news_research") == {
        "publications": 160,
        "events": 100,
        "reviewed_events": 100,
        "date_assessments": 160,
    }


@pytest.mark.asyncio
async def test_discovery_summary_lists_plan_groups_without_saved_sources():
    transport = Transport(broad_bundle(2))
    await transport.finalize(decisions(2, 1))
    stored = json.loads(
        next(r.content for r in transport.requests if r.method == "PUT")
    )
    assert stored["discovery"]["per_domain_group"] == [
        {"group": "ru-industry-media", "saved": 0, "included": 0}
    ]
