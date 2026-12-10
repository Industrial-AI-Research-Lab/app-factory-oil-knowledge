import hashlib
import json

import pytest
from snapshot_base_test_support import (
    BaseTransports,
    matching,
    round_two_evidence,
    saved_base,
    second_round,
)
from test_web_snapshot import Transports, evidence_for, snapshot, urls

from app.errors import ToolFailure

NEW = ["https://x.test/new-1", "https://x.test/new-2"]
KEPT = ("source_id", "url", "title", "text", "published_date")


def source_id(url):
    return hashlib.sha256(url.encode()).hexdigest()


def sources_by_url(payload):
    return {source["url"]: source for source in json.loads(payload)["sources"]}


async def second_snapshot(base, evidence, transports=None, **kwargs):
    transports = transports or BaseTransports(base.payload)
    result = await snapshot(
        transports, second_round(evidence, base.argument()), **kwargs
    )
    return transports, result


@pytest.mark.asyncio
async def test_copied_source_makes_no_extract_request():
    base = await saved_base(evidence_for(urls(2)))
    evidence = evidence_for(urls(2)) + round_two_evidence(NEW)
    transports, _ = await second_snapshot(base, evidence)
    assert transports.extract_requests == [NEW]


@pytest.mark.asyncio
async def test_copied_source_keeps_the_base_text_title_and_date():
    base = await saved_base(evidence_for(urls(2)))
    transports, _ = await second_snapshot(
        base, evidence_for(urls(2)) + round_two_evidence(NEW)
    )
    before = sources_by_url(base.payload)
    after = sources_by_url(transports.uploads[0])
    for url in urls(2):
        assert {key: after[url][key] for key in KEPT} == {
            key: before[url][key] for key in KEPT
        }
    assert after[NEW[0]]["text"] == f"Fresh body of {NEW[0]}"


@pytest.mark.asyncio
async def test_every_source_copied_calls_no_extract_and_still_uploads():
    base = await saved_base(evidence_for(urls(3)))
    transports, result = await second_snapshot(base, evidence_for(urls(3)))
    assert transports.extract_requests == []
    assert len(transports.uploads) == 1
    assert result.copied_source_ids == result.source_ids
    assert result.failures == [] and result.status == "ok"


@pytest.mark.asyncio
async def test_failure_recorded_in_the_base_is_extracted_again():
    failed = urls(3)[1]
    base = await saved_base(evidence_for(urls(3)), Transports(failing_urls={failed}))
    transports, result = await second_snapshot(base, evidence_for(urls(3)))
    assert transports.extract_requests == [[failed]]
    assert source_id(failed) in result.source_ids
    assert source_id(failed) not in result.copied_source_ids
    assert result.failures == []


@pytest.mark.asyncio
async def test_base_source_without_evidence_is_not_saved():
    base = await saved_base(evidence_for(urls(3)))
    _, result = await second_snapshot(base, evidence_for(urls(3)[:1]))
    assert result.source_ids == result.copied_source_ids == [source_id(urls(3)[0])]


@pytest.mark.asyncio
async def test_base_without_sources_extracts_everything():
    base = await saved_base([])
    transports, result = await second_snapshot(base, evidence_for(urls(2)))
    assert transports.extract_requests == [urls(2)]
    assert result.copied_source_ids == []
    assert len(result.source_ids) == 2


@pytest.mark.asyncio
async def test_copied_ids_are_sorted_and_disjoint_from_extracted_ids():
    base = await saved_base(evidence_for(urls(30)))
    new = [f"https://x.test/n{index}" for index in range(25)]
    _, result = await second_snapshot(
        base, evidence_for(urls(30)) + round_two_evidence(new)
    )
    copied = result.copied_source_ids
    assert copied == sorted(copied) == sorted(source_id(url) for url in urls(30))
    extracted = set(result.source_ids) - set(copied)
    assert extracted == {source_id(url) for url in new}
    assert result.source_ids == sorted(result.source_ids)


@pytest.mark.asyncio
async def test_copied_source_merges_the_matched_query_ids():
    item = evidence_for(urls(1))[0]
    base = await saved_base([matching(item, ["q02", "q01"])])
    transports, _ = await second_snapshot(base, [matching(item, ["q05", "q01"])])
    copied = sources_by_url(transports.uploads[0])[urls(1)[0]]
    assert copied["matched_query_ids"] == ["q01", "q02", "q05"]


@pytest.mark.asyncio
async def test_copied_source_is_stamped_with_the_evidence_of_this_request():
    base = await saved_base(evidence_for(urls(1)))
    evidence = evidence_for(urls(1), published="2026-09-07")
    transports, result = await second_snapshot(base, evidence)
    assert result.copied_source_ids == [source_id(urls(1)[0])]
    copied = sources_by_url(transports.uploads[0])[urls(1)[0]]
    assert copied["search_published_date"] == "2026-09-07"
    assert copied["search_receipt"] == evidence[0]["search_receipt"]


@pytest.mark.asyncio
async def test_new_sources_failing_to_extract_still_save_the_copies():
    base = await saved_base(evidence_for(urls(2)))
    transports = BaseTransports(base.payload, failing_chunks={0})
    _, result = await second_snapshot(
        base, evidence_for(urls(2)) + round_two_evidence(NEW), transports
    )
    assert result.source_ids == result.copied_source_ids
    assert {item["url"] for item in result.failures} == set(NEW)
    assert result.status == "partial" and len(transports.uploads) == 1


@pytest.mark.asyncio
async def test_base_bundle_is_downloaded_from_its_url():
    base = await saved_base(evidence_for(urls(1)))
    transports, _ = await second_snapshot(base, evidence_for(urls(1)))
    assert transports.downloads == ["https://objects.test/base"]


@pytest.mark.asyncio
async def test_request_without_base_downloads_nothing_and_copies_nothing():
    transports = BaseTransports()
    result = await snapshot(transports, second_round(evidence_for(urls(2)), None))
    assert transports.downloads == []
    assert result.copied_source_ids == []
    assert transports.extract_requests == [urls(2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "download_status, argument, code",
    [
        (404, {}, "SOURCE_DOWNLOAD_FAILED"),
        (200, {"expected_bundle_sha256": "d" * 64}, "BUNDLE_RECEIPT_INVALID"),
        (200, {"bundle_receipt": "v1." + "A" * 43}, "BUNDLE_RECEIPT_INVALID"),
    ],
)
async def test_base_that_fails_verification_stops_before_any_extract(
    download_status, argument, code
):
    base = await saved_base(evidence_for(urls(2)))
    transports = BaseTransports(base.payload, download_status=download_status)
    with pytest.raises(ToolFailure) as caught:
        await snapshot(
            transports,
            second_round(evidence_for(urls(2)), base.argument(**argument)),
        )
    assert (caught.value.code, caught.value.path) == (code, "$.base_bundle")
    assert transports.extract_requests == [] and transports.uploads == []


@pytest.mark.asyncio
async def test_base_whose_bytes_differ_from_its_signed_sha_stops_the_snapshot():
    base = await saved_base(evidence_for(urls(2)))
    transports = BaseTransports(base.payload + b" ")
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, second_round(evidence_for(urls(2)), base.argument()))
    assert (caught.value.code, caught.value.path) == (
        "SOURCE_CHECKSUM_MISMATCH",
        "$.base_bundle",
    )
    assert transports.extract_requests == [] and transports.uploads == []


@pytest.mark.asyncio
async def test_repeated_evidence_is_rejected_before_the_base_is_downloaded():
    base = await saved_base(evidence_for(urls(1)))
    transports = BaseTransports(base.payload)
    evidence = evidence_for(urls(1)) * 2
    with pytest.raises(ToolFailure) as caught:
        await snapshot(transports, second_round(evidence, base.argument()))
    assert caught.value.path == "$.search_evidence[1].source_id"
    assert transports.downloads == [] and transports.extract_requests == []
