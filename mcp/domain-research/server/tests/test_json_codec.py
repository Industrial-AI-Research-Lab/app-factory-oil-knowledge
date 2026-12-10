import pytest
from app.json_codec import canonical_json_bytes, finite_float, strict_json_loads


def test_canonical_bytes_sort_keys_and_drop_spaces():
    assert canonical_json_bytes({"b": [1, 2], "a": {"d": None, "c": "é"}}) == (
        b'{"a":{"c":"\xc3\xa9","d":null},"b":[1,2]}'
    )


def test_canonical_bytes_can_escape_non_ascii():
    assert canonical_json_bytes({"a": "é"}, ensure_ascii=True) == b'{"a":"\\u00e9"}'


def test_canonical_bytes_reject_nan():
    with pytest.raises(ValueError):
        canonical_json_bytes({"value": float("nan")})


def test_strict_loads_rejects_nan_constant():
    with pytest.raises(ValueError):
        strict_json_loads('{"value": NaN}')


def test_strict_loads_rejects_infinite_float_literal():
    with pytest.raises(ValueError):
        strict_json_loads('{"value": 1e400}')


def test_strict_loads_keeps_unicode_and_large_integers():
    assert strict_json_loads('{"text": "межфазное", "n": 1' + "0" * 400 + "}") == {
        "text": "межфазное",
        "n": 10**400,
    }


@pytest.mark.parametrize("literal", ["inf", "-inf", "nan", "1e400"])
def test_finite_float_rejects_non_finite_literals(literal):
    with pytest.raises(ValueError):
        finite_float(literal)


def test_finite_float_parses_ordinary_numbers():
    assert finite_float("12.4") == 12.4
