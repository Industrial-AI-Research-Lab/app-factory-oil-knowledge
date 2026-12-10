import json
from dataclasses import replace

import pytest
from calculator_scale_test_support import (
    bulk_facts_fixture,
    mutate_unit,
    ontology_with_optional_unit,
)
from calculator_test_support import (
    calculator_artifacts,
    facts_with_early_bad_row,
    fails_validate,
    mutate_value_json,
    pinned_spec,
    run_validate,
)

from app.calculators.dataset import _required_condition_keys, _skip_counts
from app.calculators.spec import parse_spec
from app.config import Settings


@pytest.mark.asyncio
async def test_row_cap_marks_dataset_truncated(httpx_mock, monkeypatch):
    monkeypatch.setenv("MAX_QUERY_ROWS", "2")
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    await run_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        pinned_spec(ontology_bytes, collection_bytes),
    )
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    ift = bundle["dataset"]["inputs"]["ift"]
    assert ift["truncated"] is True and ift["row_count"] == 2


@pytest.mark.asyncio
async def test_row_cap_applies_to_usable_rows_only(httpx_mock, monkeypatch):
    monkeypatch.setenv("MAX_QUERY_ROWS", "2")
    ontology_bytes, collection_bytes = await calculator_artifacts(
        httpx_mock, facts_with_early_bad_row
    )
    await run_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        pinned_spec(ontology_bytes, collection_bytes),
    )
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    ift = bundle["dataset"]["inputs"]["ift"]
    assert [row["observation_id"] for row in ift["rows"]] == [
        "observation:a-25",
        "observation:a-75",
    ]
    assert ift["row_count"] == 2 and ift["truncated"] is True


@pytest.mark.asyncio
async def test_overflowing_integer_value_is_treated_as_non_numeric(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    mutated = mutate_value_json(collection_bytes, "observation:a-25", "1" + "0" * 400)
    spec = pinned_spec(ontology_bytes, mutated)
    result = await run_validate(httpx_mock, ontology_bytes, mutated, spec)
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    ift = bundle["dataset"]["inputs"]["ift"]
    assert "observation:a-25" not in [row["observation_id"] for row in ift["rows"]]
    assert ift["skipped"]["non_numeric"] == 1
    assert result.row_counts == {"ift": 2}


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_user_input_range_touching_a_pole_fails_and_names_the_input(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(
        ontology_bytes, collection_bytes, formula="viscosity / velocity / ift"
    )
    spec["inputs"][1]["range"] = [0, 1e-4]
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_DOMAIN"
    )
    assert "velocity=0" in str(error)


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_second_user_input_range_is_checked(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(
        ontology_bytes, collection_bytes, formula="velocity / viscosity / ift"
    )
    spec["inputs"][2]["range"] = [0, 100]
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_DOMAIN"
    )
    assert "viscosity=0" in str(error)


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_user_input_range_near_float_max_does_not_overflow(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(
        ontology_bytes,
        collection_bytes,
        formula="velocity * 10 + ift * 0 + viscosity * 0",
    )
    spec["inputs"][1]["range"] = [0, 1.7e308]
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_DOMAIN"
    )
    assert "velocity=" in str(error)


@pytest.mark.asyncio
async def test_type_with_three_thousand_observations_validates(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(
        httpx_mock, bulk_facts_fixture
    )
    result = await run_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        pinned_spec(ontology_bytes, collection_bytes),
    )
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    ift = bundle["dataset"]["inputs"]["ift"]
    assert ift["row_count"] == 200 and ift["truncated"] is True
    assert ift["skipped"]["total"] == 3000
    assert result.row_counts == {"ift": 200}


@pytest.mark.asyncio
async def test_skip_scan_budget_exhaustion_keeps_the_tool_alive(
    httpx_mock, monkeypatch
):
    monkeypatch.setenv("CALCULATOR_SCAN_BUDGET", "50")
    ontology_bytes, collection_bytes = await calculator_artifacts(
        httpx_mock, bulk_facts_fixture
    )
    await run_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        pinned_spec(ontology_bytes, collection_bytes),
    )
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    skipped = bundle["dataset"]["inputs"]["ift"]["skipped"]
    assert skipped["total"] == 3000
    assert skipped["scanned"] < skipped["total"]
    assert skipped["complete"] is False


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_null_unit_input_reports_unit_skips_when_rows_carry_units(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(
        httpx_mock, ontology=ontology_with_optional_unit()
    )
    spec = pinned_spec(ontology_bytes, collection_bytes)
    spec["inputs"][0]["unit"] = None
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_BINDING_EMPTY"
    )
    assert "unit=5" in str(error)


@pytest.mark.asyncio
async def test_null_unit_row_is_counted_against_a_unit_input(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    mutated = mutate_unit(collection_bytes, "observation:a-75", None)
    spec = pinned_spec(ontology_bytes, mutated)
    result = await run_validate(httpx_mock, ontology_bytes, mutated, spec)
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    ift = bundle["dataset"]["inputs"]["ift"]
    assert "observation:a-75" not in [row["observation_id"] for row in ift["rows"]]
    assert ift["skipped"]["unit"] == 2
    assert result.row_counts == {"ift": 2}


async def _first_input(httpx_mock, tmp_path):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    path = tmp_path / "collection.sqlite3"
    path.write_bytes(collection_bytes)
    item = parse_spec(
        pinned_spec(ontology_bytes, collection_bytes)
    ).collection_inputs()[0]
    return path, item, _required_condition_keys(item)


@pytest.mark.asyncio
async def test_failed_type_count_is_reported_as_incomplete_without_a_total(
    httpx_mock, tmp_path
):
    path, item, keys = await _first_input(httpx_mock, tmp_path)
    settings = replace(Settings.from_env(), sqlite_operation_budget=1)

    skipped = _skip_counts(path, item, keys, settings)

    assert skipped["total"] is None and skipped["complete"] is False
    assert skipped["scanned"] == 0


@pytest.mark.asyncio
async def test_failed_skip_scan_is_reported_as_incomplete_with_the_total(
    httpx_mock, tmp_path
):
    path, item, keys = await _first_input(httpx_mock, tmp_path)
    settings = replace(Settings.from_env(), calculator_scan_budget=1)

    skipped = _skip_counts(path, item, keys, settings)

    assert skipped["total"] == 5 and skipped["complete"] is False
    assert skipped["scanned"] == 0


@pytest.mark.asyncio
async def test_full_scan_is_reported_as_complete(httpx_mock, tmp_path):
    path, item, keys = await _first_input(httpx_mock, tmp_path)

    skipped = _skip_counts(path, item, keys, Settings.from_env())

    assert skipped["complete"] is True and skipped["scanned"] == skipped["total"] == 5
