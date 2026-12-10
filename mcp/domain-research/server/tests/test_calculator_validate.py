import hashlib
import json

import pytest
from calculator_test_support import (
    calculator_artifacts,
    fails_validate,
    pinned_spec,
    run_validate,
    stage,
)

URLS = (
    "https://objects.test/collection",
    "https://objects.test/ontology",
    "https://objects.test/calculator-upload",
)


@pytest.mark.asyncio
async def test_uploads_canonical_bundle_with_rows_samples_and_sensitivity(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    result = await run_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        pinned_spec(ontology_bytes, collection_bytes),
    )
    uploaded = httpx_mock.get_requests()[-1].content
    bundle = json.loads(uploaded)
    assert (
        uploaded
        == json.dumps(
            bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    )
    assert (
        bundle["kind"] == "calculator" and bundle["calculator_id"] == "capillary_number"
    )
    rows = bundle["dataset"]["inputs"]["ift"]["rows"]
    assert [row["observation_id"] for row in rows] == [
        "observation:a-25",
        "observation:a-75",
        "observation:b-75",
    ]
    assert (
        rows[0]["quote"].startswith("Sample A shows")
        and rows[0]["subject_label"] == "Sample A"
    )
    assert bundle["dataset"]["inputs"]["ift"]["skipped"] == {
        "non_numeric": 0,
        "unit": 1,
        "conditions": 1,
        "scanned": 5,
        "total": 5,
        "complete": True,
    }
    assert [sample["picks"]["ift"] for sample in bundle["dataset"]["samples"]] == [
        "observation:a-25",
        "observation:a-75",
        "observation:b-75",
    ]
    assert bundle["dataset"]["samples"][0]["outputs"]["nc"] == pytest.approx(
        1.0 * 1e-6 / (8.2 / 1000)
    )
    assert (
        bundle["dataset"]["sensitivity"]["input_id"] == "velocity"
        and len(bundle["dataset"]["sensitivity"]["points"]) == 25
    )
    assert bundle["dataset"]["sensitivity"]["points"][-1]["x"] == 1e-4
    assert result.row_counts == {"ift": 3} and result.sample_count == 3
    assert result.sha256 == hashlib.sha256(
        uploaded
    ).hexdigest() and result.size_bytes == len(uploaded)


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_rejects_formula_identifier_outside_inputs(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(
        ontology_bytes, collection_bytes, formula="viscosity * speed / ift"
    )
    await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_INVALID"
    )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_rejects_unused_input(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes, formula="velocity / ift")
    await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_INVALID"
    )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_rejects_spec_pinned_to_other_artifacts(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes, collection_sha256="c" * 64)
    await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_PIN_MISMATCH"
    )
    spec = pinned_spec(ontology_bytes, collection_bytes, ontology_sha256="d" * 64)
    await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_PIN_MISMATCH"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "binding_change, code",
    [
        ({"observation_type": "viscosity"}, "CALCULATOR_BINDING_UNKNOWN"),
        ({"subject_type": "component"}, "CALCULATOR_BINDING_SUBJECT_INVALID"),
        (
            {"condition_filters": {"interfacial_tension.pressure": {"required": True}}},
            "CALCULATOR_BINDING_CONDITION_UNKNOWN",
        ),
    ],
)
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_rejects_bindings_that_do_not_match_the_ontology(
    httpx_mock, binding_change, code
):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes)
    spec["inputs"][0]["binding"] = {**spec["inputs"][0]["binding"], **binding_change}
    await fails_validate(httpx_mock, ontology_bytes, collection_bytes, spec, code)


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_rejects_null_unit_when_the_type_requires_one(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes)
    spec["inputs"][0]["unit"] = None
    await fails_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        spec,
        "CALCULATOR_BINDING_TYPE_INVALID",
    )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_unit_mismatch_rows_are_skipped_and_empty_binding_fails(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes)
    spec["inputs"][0]["unit"] = "dyn/cm"
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_BINDING_EMPTY"
    )
    assert "unit=5" in str(error) and "conditions=0" in str(error)


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_threshold_may_cite_an_existing_observation_only(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes)
    spec["thresholds"][0]["source"] = "observation:a-75"
    result = await run_validate(httpx_mock, ontology_bytes, collection_bytes, spec)
    assert result.sample_count == 3
    spec["thresholds"][0]["source"] = "observation:missing"
    await fails_validate(
        httpx_mock,
        ontology_bytes,
        collection_bytes,
        spec,
        "CALCULATOR_THRESHOLD_UNKNOWN",
    )


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_sample_domain_error_names_the_observation(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(
        ontology_bytes,
        collection_bytes,
        formula="interp(ift, 9, 1, 10, 2) * velocity * viscosity",
    )
    error = await fails_validate(
        httpx_mock, ontology_bytes, collection_bytes, spec, "CALCULATOR_FORMULA_DOMAIN"
    )
    assert "observation:a-25" in str(error)


@pytest.mark.asyncio
async def test_spec_without_user_inputs_has_no_sensitivity(httpx_mock):
    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes, formula="ift * 2")
    spec["inputs"] = spec["inputs"][:1]
    await run_validate(httpx_mock, ontology_bytes, collection_bytes, spec)
    bundle = json.loads(httpx_mock.get_requests()[-1].content)
    assert bundle["dataset"]["sensitivity"] is None


@pytest.mark.asyncio
async def test_tool_returns_error_envelope_for_invalid_spec():
    from fastmcp import Client

    from app.server import mcp

    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_calculator_spec",
            {
                "collection_url": "https://objects.test/collection",
                "expected_collection_sha256": "b" * 64,
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": "a" * 64,
                "spec": {"schema_version": 2},
                "upload_url": "https://objects.test/calculator-upload",
            },
        )
    payload = (
        result.data if hasattr(result, "data") else json.loads(result.content[0].text)
    )
    assert (
        payload["status"] == "error"
        and payload["error"]["code"] == "CALCULATOR_SPEC_INVALID"
    )


@pytest.mark.asyncio
async def test_tool_success_envelope_carries_result_fields(httpx_mock):
    from fastmcp import Client

    from app.server import mcp

    ontology_bytes, collection_bytes = await calculator_artifacts(httpx_mock)
    spec = pinned_spec(ontology_bytes, collection_bytes)
    stage(httpx_mock, ontology_bytes, collection_bytes)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_calculator_spec",
            {
                "collection_url": URLS[0],
                "expected_collection_sha256": hashlib.sha256(
                    collection_bytes
                ).hexdigest(),
                "ontology_url": URLS[1],
                "expected_ontology_sha256": hashlib.sha256(ontology_bytes).hexdigest(),
                "spec": spec,
                "upload_url": URLS[2],
            },
        )
    payload = (
        result.data if hasattr(result, "data") else json.loads(result.content[0].text)
    )
    uploaded = httpx_mock.get_requests()[-1].content
    assert payload["status"] == "ok"
    assert payload["row_counts"] == {"ift": 3}
    assert payload["size_bytes"] == len(uploaded)
