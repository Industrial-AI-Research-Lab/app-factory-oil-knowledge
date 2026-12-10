import json

import pytest
from news_test_support import NewsObjectTransport, bundle_bytes


@pytest.mark.asyncio
async def test_empty_final_result_preserves_the_no_sources_limitation():
    bundle = json.loads(bundle_bytes())
    bundle["sources"] = []
    transport = NewsObjectTransport(json.dumps(bundle).encode())

    async with transport.client:
        result = await transport.finalize(
            decisions={"publications": [], "events": []},
            critique={"correction_cycle": 0, "notes": []},
        )

    saved = json.loads(transport.uploaded_bytes())
    assert result.publication_count == result.event_count == 0
    assert saved["limitations"] == [
        "В сохранённом snapshot нет извлечённых источников."
    ]
