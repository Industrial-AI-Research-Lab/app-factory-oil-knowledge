import json
from copy import deepcopy

import pytest
from app.errors import ToolFailure
from news_test_support import SOURCE_A, NewsObjectTransport, reviewed_decisions


@pytest.mark.asyncio
async def test_resolved_critique_keeps_removed_event_reference():
    draft = reviewed_decisions()
    decisions = deepcopy(draft)
    for publication in decisions["publications"]:
        publication["decision"] = "exclude"
    decisions["events"] = []
    critique = {
        "correction_cycle": 1,
        "reviewed_events": draft["events"],
        "notes": [
            {
                "id": "finding-1",
                "source_ids": [SOURCE_A],
                "event_ids": ["event-1"],
                "issue": "Unsupported event",
                "action": "Remove the event",
                "resolution": "resolved",
                "resolution_reason": "Excluded both publications and removed event",
            }
        ],
    }
    transport = NewsObjectTransport()
    async with transport.client:
        result = await transport.finalize(decisions=decisions, critique=critique)
    assert result.event_count == 0
    stored = json.loads(transport.uploaded_bytes())
    assert stored["critique"]["notes"][0]["event_ids"] == ["event-1"]
    assert stored["critique"]["reviewed_events"] == [
        event | {"companies": [], "adoption": None} for event in draft["events"]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation", ["unknown_event", "unknown_source", "unresolved", "no_correction"]
)
async def test_removed_event_cannot_bypass_review_boundaries(mutation):
    draft = reviewed_decisions()
    decisions = deepcopy(draft)
    for publication in decisions["publications"]:
        publication["decision"] = "exclude"
    decisions["events"] = []
    critique = {
        "reviewed_events": draft["events"],
        "correction_cycle": 1,
        "notes": [
            {
                "id": "note",
                "source_ids": [SOURCE_A],
                "event_ids": ["event-1"],
                "issue": "Unsupported event",
                "action": "Remove",
                "resolution": "resolved",
                "resolution_reason": "Removed",
            }
        ],
    }
    if mutation == "unknown_event":
        critique["notes"][0]["event_ids"] = ["unknown"]
    elif mutation == "unknown_source":
        critique["reviewed_events"][0]["source_ids"] = ["f" * 64]
    elif mutation == "unresolved":
        critique["notes"][0]["resolution"] = "unresolved"
    else:
        critique["correction_cycle"] = 0
    transport = NewsObjectTransport()
    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions, critique=critique)
    assert caught.value.code == "NEWS_CRITIQUE_INVALID"
    assert all(r.method != "PUT" for r in transport.requests)
