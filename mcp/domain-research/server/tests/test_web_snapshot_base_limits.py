import asyncio
import hashlib
import json

import pytest
from snapshot_base_test_support import (
    BaseTransports,
    SavedBase,
    round_two_evidence,
    saved_base,
    second_round,
)
from test_web_snapshot import KEY, Transports, evidence_for, snapshot, urls
from test_web_snapshot_determinism import v2_request
from test_web_snapshot_failures import ScriptedTransports, page

from app.errors import ToolFailure
from app.json_codec import canonical_json_bytes
from app.web_source_receipts import issue_bundle_receipt

NEW = ["https://x.test/new-1", "https://x.test/new-2"]
TASK_8_DIGEST = "57bfc71496d7090fcfccfa54d38b075729d79325d18adcbeda4676bc623c9360"
TASK_8_BUNDLE = "2631af1467c353376cd237778d01940f19205a14b8ffb204f98b7e85dd4a4735"


async def second_snapshot(base, evidence, argument=None, **kwargs):
    transports = BaseTransports(base.payload)
    result = await snapshot(
        transports,
        second_round(evidence, argument or base.argument()),
        **kwargs,
    )
    return transports, result


def round_two():
    return evidence_for(urls(2)) + round_two_evidence(NEW)


@pytest.mark.asyncio
async def test_input_digest_differs_with_another_base():
    first = await saved_base(evidence_for(urls(2)))
    other = await saved_base(evidence_for(urls(3)))
    _, with_first = await second_snapshot(first, round_two())
    _, with_other = await second_snapshot(other, round_two())
    assert with_first.input_digest != with_other.input_digest


@pytest.mark.asyncio
async def test_input_digest_is_equal_for_the_same_base():
    base = await saved_base(evidence_for(urls(2)))
    _, first = await second_snapshot(base, round_two())
    _, again = await second_snapshot(base, round_two())
    assert first.input_digest == again.input_digest


@pytest.mark.asyncio
async def test_input_digest_ignores_the_case_of_the_base_sha():
    base = await saved_base(evidence_for(urls(2)))
    upper = base.argument(expected_bundle_sha256=base.result.bundle_sha256.upper())
    _, lower_result = await second_snapshot(base, round_two())
    _, upper_result = await second_snapshot(base, round_two(), upper)
    assert lower_result.input_digest == upper_result.input_digest


@pytest.mark.asyncio
async def test_input_digest_differs_with_and_without_a_base():
    base = await saved_base(evidence_for(urls(2)))
    _, with_base = await second_snapshot(base, round_two())
    without = await snapshot(Transports(), second_round(round_two(), None))
    assert with_base.input_digest != without.input_digest


@pytest.mark.asyncio
async def test_request_without_base_keeps_its_earlier_digest_and_bytes():
    transports = Transports()
    result = await snapshot(transports, v2_request(evidence_for(urls(3))))
    assert result.input_digest == TASK_8_DIGEST
    assert hashlib.sha256(transports.uploads[0]).hexdigest() == TASK_8_BUNDLE


@pytest.mark.asyncio
async def test_copies_fill_the_cap_first_and_the_new_chunk_is_marked_too_large():
    base = await saved_base(evidence_for(urls(2)))
    _, whole = await second_snapshot(base, round_two())
    transports, result = await second_snapshot(
        base, round_two(), max_bundle_bytes=whole.size_bytes - 1
    )
    assert transports.extract_requests == [NEW]
    assert result.source_ids == result.copied_source_ids
    assert sorted((item["url"], item["code"]) for item in result.failures) == [
        (url, "SOURCE_TOO_LARGE") for url in NEW
    ]
    assert len(transports.uploads[0]) <= whole.size_bytes - 1


async def large_base():
    transports = ScriptedTransports(
        lambda index, chunk: {
            "results": [page(url, raw_content="x" * 100_000) for url in chunk]
        }
    )
    return await saved_base(evidence_for(urls(3)), transports)


@pytest.mark.asyncio
async def test_copies_alone_over_the_cap_fail_before_any_extract():
    base = await large_base()
    transports = BaseTransports(base.payload)
    with pytest.raises(ToolFailure) as caught:
        await snapshot(
            transports,
            second_round(
                evidence_for(urls(3)) + round_two_evidence(NEW), base.argument()
            ),
            max_bundle_bytes=200_000,
        )
    assert caught.value.code == "SOURCE_TOO_LARGE"
    assert transports.extract_requests == [] and transports.uploads == []


@pytest.mark.asyncio
async def test_spent_budget_still_saves_the_copies():
    base = await saved_base(evidence_for(urls(2)))
    transports, result = await second_snapshot(base, round_two(), budget_seconds=0)
    assert transports.extract_requests == []
    assert result.source_ids == result.copied_source_ids
    assert {item["code"] for item in result.failures} == {"PROVIDER_TIMEOUT"}
    assert len(transports.uploads) == 1


class SlowBaseTransports(BaseTransports):
    async def _object(self, http_request):
        if http_request.method == "GET":
            await asyncio.sleep(0.3)
        return super()._object(http_request)


@pytest.mark.asyncio
async def test_base_download_does_not_spend_the_extract_budget():
    base = await saved_base(evidence_for(urls(2)))
    transports = SlowBaseTransports(base.payload)
    result = await snapshot(
        transports, second_round(round_two(), base.argument()), budget_seconds=0.2
    )
    assert transports.extract_requests == [NEW]
    assert result.failures == []


def signed_base(payload):
    sha = hashlib.sha256(payload).hexdigest()

    class Result:
        bundle_sha256 = sha
        bundle_receipt = issue_bundle_receipt(sha, KEY)

    return SavedBase(payload, Result)


@pytest.mark.asyncio
@pytest.mark.parametrize("matched", ["q01", [1], None])
async def test_signed_base_with_malformed_matched_ids_is_rejected(matched):
    bundle = json.loads((await saved_base(evidence_for(urls(1)))).payload)
    bundle["sources"][0]["matched_query_ids"] = matched
    base = signed_base(canonical_json_bytes(bundle))
    transports = BaseTransports(base.payload)
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, second_round(evidence_for(urls(1)), base.argument()))
    assert (caught.value.code, caught.value.path) == (
        "SOURCE_BUNDLE_INVALID",
        "$.base_bundle",
    )
    assert transports.extract_requests == [] and transports.uploads == []


@pytest.mark.asyncio
async def test_signed_base_without_matched_ids_keeps_the_evidence_ids():
    bundle = json.loads((await saved_base(evidence_for(urls(1)))).payload)
    del bundle["sources"][0]["matched_query_ids"]
    base = signed_base(canonical_json_bytes(bundle))
    transports, result = await second_snapshot(base, evidence_for(urls(1)))
    saved = json.loads(transports.uploads[0])["sources"][0]
    assert result.copied_source_ids == [saved["source_id"]]
    assert saved["matched_query_ids"] == ["q01"]
