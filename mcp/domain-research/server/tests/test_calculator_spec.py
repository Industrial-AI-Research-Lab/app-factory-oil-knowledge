import copy

import pytest
from calculator_test_support import spec_fixture

from app.calculators.spec import canonical_spec, parse_spec
from app.errors import ToolFailure


def test_parses_the_reference_spec_and_keeps_every_field():
    spec = parse_spec(spec_fixture())
    assert spec.calculator_id == "capillary_number"
    assert [item.id for item in spec.inputs] == ["ift", "velocity", "viscosity"]
    assert (
        spec.inputs[0]
        .binding.condition_filters["interfacial_tension.temperature_c"]
        .required
        is True
    )
    assert canonical_spec(spec)["inputs"][1]["range"] == [1e-8, 1e-4]


def _rejects(mutate, code="CALCULATOR_SPEC_INVALID"):
    value = copy.deepcopy(spec_fixture())
    mutate(value)
    with pytest.raises(ToolFailure) as info:
        parse_spec(value)
    assert info.value.code == code


def test_rejects_non_object_and_wrong_schema_version():
    with pytest.raises(ToolFailure) as info:
        parse_spec([])
    assert info.value.code == "CALCULATOR_SPEC_INVALID"
    _rejects(lambda s: s.update(schema_version=2))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(calculator_id="Capillary"),
        lambda s: s.update(inputs=[]),
        lambda s: s.update(inputs=[s["inputs"][1], s["inputs"][2]]),
        lambda s: s["inputs"][0].update(default=1.0),
        lambda s: s["inputs"][0].pop("binding"),
        lambda s: s["inputs"][1].update(binding=s["inputs"][0]["binding"]),
        lambda s: s["inputs"][1].update(range=[1.0, 1.0]),
        lambda s: s["inputs"][1].update(default=5.0),
        lambda s: s["inputs"][1].update(default=True),
        lambda s: s["inputs"][1].update(id="ift"),
        lambda s: s["outputs"][0].update(id="ift"),
        lambda s: s.update(outputs=[]),
        lambda s: s.update(outputs=s["outputs"] * 2),
        lambda s: s["thresholds"][0].update(output="other"),
        lambda s: s["thresholds"][0].update(compare="=="),
        lambda s: s["thresholds"][0].update(source=""),
        lambda s: s.update(formula=""),
        lambda s: s.update(formula="x" * 2001),
        lambda s: s.update(ontology_sha256="abc"),
        lambda s: s.update(extra=1),
        lambda s: s["inputs"][0].update(unit=""),
        lambda s: s["inputs"][0]["binding"].update(select="first_row"),
        lambda s: s["inputs"][1].update(default=10**400),
        lambda s: s["thresholds"][0].update(value=10**400),
        lambda s: s["inputs"][1].update(range=[0, 10**400]),
    ],
)
def test_rejects_malformed_specs(mutate):
    _rejects(mutate)


def test_accepts_a_range_endpoint_at_the_edge_of_float_range():
    value = copy.deepcopy(spec_fixture())
    value["inputs"][1]["range"] = [0, 1e308]
    spec = parse_spec(value)
    assert spec.inputs[1].range == [0, 1e308]


def test_allows_null_unit_and_no_thresholds():
    value = copy.deepcopy(spec_fixture())
    value["inputs"][0]["unit"] = None
    value["thresholds"] = []
    assert parse_spec(value).inputs[0].unit is None


def test_canonical_spec_is_json_ready_and_stable():
    first, second = canonical_spec(parse_spec(spec_fixture())), canonical_spec(
        parse_spec(spec_fixture())
    )
    assert (
        first == second
        and first["schema_version"] == 1
        and first["inputs"][0]["default"] is None
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(validity=[""]),
        lambda s: s.update(validity=[" x "]),
        lambda s: s.update(assumptions=[""]),
        lambda s: s.update(assumptions=[" x "]),
    ],
)
def test_rejects_blank_validity_or_assumption_items(mutate):
    _rejects(mutate)


def test_rejects_untrimmed_condition_filter_keys():
    _rejects(
        lambda s: s["inputs"][0]["binding"]["condition_filters"].update(
            {"": {"required": True}}
        )
    )
    _rejects(
        lambda s: s["inputs"][0]["binding"]["condition_filters"].update(
            {" x ": {"required": True}}
        )
    )
