import math

import pytest

from app.calculators.formula import FormulaError, evaluate, parse_formula


@pytest.mark.parametrize(
    "text, values, expected",
    [
        (
            "viscosity * velocity / (ift / 1000)",
            {"viscosity": 2.0, "velocity": 1e-6, "ift": 10.0},
            2e-4,
        ),
        ("2 ^ 3 ^ 2", {}, 512.0),
        ("-2 ^ 2", {}, -4.0),
        ("min(a, b, 3) + max(1, a) - abs(-2)", {"a": 5.0, "b": 4.0}, 6.0),
        ("log(exp(1.5))", {}, 1.5),
        ("sqrt(16) * 1e-3", {}, 0.004),
        ("interp(2, 1, 10, 3, 30)", {}, 20.0),
        ("(a + b) * (a - b)", {"a": 3.0, "b": 1.0}, 8.0),
    ],
)
def test_evaluates_supported_expressions(text, values, expected):
    assert math.isclose(evaluate(parse_formula(text), values), expected, rel_tol=1e-12)


def test_collects_identifiers_in_source_order_free_form():
    assert parse_formula("b * a + min(c, a)").identifiers == frozenset({"a", "b", "c"})


@pytest.mark.parametrize(
    "text",
    [
        "1 +",
        "a b",
        "foo(1)",
        "min(1)",
        "interp(1, 2)",
        "1 = 1",
        "a.b",
        "1e",
        "((1)",
        "1 // 2",
        "x[0]",
        "__import__('os')",
    ],
)
def test_rejects_invalid_syntax_and_unknown_functions(text):
    with pytest.raises(FormulaError) as info:
        parse_formula(text)
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"


def test_rejects_formula_longer_than_limit_and_deeper_than_limit():
    with pytest.raises(FormulaError) as long_error:
        parse_formula("1 + " * 700 + "1")
    assert long_error.value.code == "CALCULATOR_FORMULA_INVALID"
    with pytest.raises(FormulaError) as deep_error:
        parse_formula("(" * 33 + "1" + ")" * 33)
    assert deep_error.value.code == "CALCULATOR_FORMULA_INVALID"


@pytest.mark.parametrize(
    "text, values",
    [
        ("1 / x", {"x": 0.0}),
        ("log(x)", {"x": 0.0}),
        ("sqrt(x)", {"x": -1.0}),
        ("exp(x)", {"x": 1000.0}),
        ("(-8) ^ 0.5", {}),
        ("interp(x, 1, 1, 1, 2)", {"x": 1.0}),
    ],
)
def test_domain_errors_are_reported_with_the_domain_code(text, values):
    with pytest.raises(FormulaError) as info:
        evaluate(parse_formula(text), values)
    assert info.value.code == "CALCULATOR_FORMULA_DOMAIN"


def test_interp_outside_range_is_a_domain_error():
    with pytest.raises(FormulaError) as info:
        evaluate(parse_formula("interp(x, 1, 10, 3, 30)"), {"x": 3.5})
    assert info.value.code == "CALCULATOR_FORMULA_DOMAIN"


def test_missing_variable_value_is_a_domain_error_not_a_key_error():
    with pytest.raises(FormulaError) as info:
        evaluate(parse_formula("a + 1"), {})
    assert info.value.code == "CALCULATOR_FORMULA_DOMAIN"


def test_non_numeric_value_is_rejected():
    with pytest.raises(FormulaError):
        evaluate(parse_formula("a + 1"), {"a": "12"})
    with pytest.raises(FormulaError):
        evaluate(parse_formula("a + 1"), {"a": True})


def test_rejects_non_finite_number_literal():
    with pytest.raises(FormulaError) as info:
        parse_formula("1e400")
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"


def test_negation_of_overflowing_value_is_a_domain_error():
    with pytest.raises(FormulaError) as info:
        evaluate(parse_formula("-(1e308 * 10)"), {})
    assert info.value.code == "CALCULATOR_FORMULA_DOMAIN"


@pytest.mark.parametrize(
    "text",
    [
        "1\x1c+1",  # Python str.isspace() quirk: FS/GS/RS/US are "whitespace"
        "1\x85+1",  # NEL: Unicode White_Space=Yes, but not JS's \s
        "٣+1",  # Arabic-Indic digit three: Unicode decimal digit, not ASCII
        "1﻿+1",  # BOM: matched by a plain JS \s, not by Python's \s
    ],
)
def test_rejects_unicode_whitespace_and_digits(text):
    with pytest.raises(FormulaError) as info:
        parse_formula(text)
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"


def test_rejects_more_than_400_tokens():
    with pytest.raises(FormulaError) as info:
        parse_formula("+".join(["1"] * 201))  # 201 numbers + 200 "+" = 401 tokens
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"


def test_399_token_chain_parses_and_evaluates():
    formula = parse_formula("+".join(["1"] * 200))  # 200 + 199 = 399 tokens
    assert evaluate(formula, {}) == 200.0


def test_999_term_chain_is_invalid_not_a_recursion_error():
    text = "+".join(["1"] * 999)
    with pytest.raises(FormulaError) as info:
        parse_formula(text)
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"


def test_1999_unary_minuses_is_invalid_not_a_recursion_error():
    text = "-" * 1999 + "1"
    with pytest.raises(FormulaError) as info:
        parse_formula(text)
    assert info.value.code == "CALCULATOR_FORMULA_INVALID"
