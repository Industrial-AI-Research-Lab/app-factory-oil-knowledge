import json

import pytest
from app.errors import ToolFailure
from news_test_support import (
    SOURCE_A,
    NewsObjectTransport,
    bundle_bytes,
    reviewed_decisions,
)

TEXT_A = "Acme Energy began a polymer pilot with Beta Labs. Field trial improved oil recovery."
TEXT_B = "«Нефтегаз» внедрил полимерное заводнение. Field trial improved oil recovery."
ACME = {
    "name": "Acme Energy",
    "role": "developer",
    "source_id": SOURCE_A,
    "quote": "Acme Energy began a polymer pilot",
}
BETA = {
    "name": "Beta Labs",
    "role": "partner",
    "source_id": SOURCE_A,
    "quote": "with Beta Labs",
}
PILOT = {"stage": "pilot", "source_id": SOURCE_A, "quote": "began a polymer pilot"}


def attributed_bundle() -> bytes:
    bundle = json.loads(bundle_bytes())
    bundle["sources"][0]["text"] = TEXT_A
    bundle["sources"][1]["text"] = TEXT_B
    return json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()


async def uploaded(**fields) -> bytes:
    decisions = reviewed_decisions()
    decisions["events"][0].update(fields)
    transport = NewsObjectTransport(attributed_bundle())
    async with transport.client:
        await transport.finalize(decisions=decisions)
    return transport.uploaded_bytes()


async def stored_event(**fields) -> dict:
    return json.loads(await uploaded(**fields))["events"][0]


async def rejection(base: dict | None = None, **fields) -> tuple[str, list[str]]:
    decisions = base if base is not None else reviewed_decisions()
    decisions["events"][0].update(fields)
    transport = NewsObjectTransport(attributed_bundle())
    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)
    return caught.value.code, [request.method for request in transport.requests]
