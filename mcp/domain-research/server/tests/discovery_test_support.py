import json

import httpx

from app.config import Settings
from app.query_plan import QueryPlan
from app.web_discovery import DiscoveryRequest, discover_web_sources_impl

KEY = "test-bundle-receipt-key-000000000000"
TEXTS = [f"query {index}" for index in range(1, 7)]


def settings(**overrides):
    return Settings(
        host="127.0.0.1",
        port=8003,
        tavily_api_key="test-key",
        bundle_receipt_key=KEY,
        tavily_base_url="https://api.tavily.test",
        **overrides,
    )


def row(url, score=0.5, published="2026-09-05", content="text"):
    return {
        "title": f"Title {url}",
        "url": url,
        "content": content,
        "score": score,
        "published_date": published,
    }


class PlanTransport:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        response = self.responses.get(payload["query"], {"results": []})
        if isinstance(response, int):
            return httpx.Response(response, json={})
        return httpx.Response(200, json=response)


def plan_payload(texts=TEXTS, domains=None):
    return {
        "catalog_version": "1.0.0",
        "queries": [
            {
                "id": f"q{index:02d}",
                "text": text,
                "language": "ru",
                "subtopic": "s",
                "domain_group": "g" if (domains or {}).get(text) else None,
                "include_domains": (domains or {}).get(text, []),
            }
            for index, text in enumerate(texts, 1)
        ],
    }


def plan(texts=TEXTS, domains=None):
    return QueryPlan.model_validate(plan_payload(texts, domains))


async def discover(responses, **kwargs):
    transport = PlanTransport(responses)
    request = DiscoveryRequest(plan=kwargs.pop("plan", plan()), **kwargs)
    async with transport.client:
        result = await discover_web_sources_impl(
            request, transport.client, settings=settings(), request_id="disc-1"
        )
    return result, transport
