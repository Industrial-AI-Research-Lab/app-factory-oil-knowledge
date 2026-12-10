import json

import pytest
from news_test_support import bundle_bytes

from app.errors import ToolFailure
from app.saved_bundle import parse_saved_bundle

CODES = [
    "PROVIDER_FAILED",
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "PROVIDER_RESPONSE_INVALID",
    "PROVIDER_RESPONSE_TOO_LARGE",
    "SOURCE_TOO_LARGE",
]


def with_failures(*failures):
    bundle = json.loads(bundle_bytes())
    bundle["failures"] = list(failures)
    return json.dumps(bundle).encode()


@pytest.mark.parametrize("code", CODES)
def test_every_failure_code_is_accepted(code):
    failure = {"url": "https://failed.test/a", "code": code}
    assert parse_saved_bundle(with_failures(failure))["failures"] == [failure]


def test_failure_with_a_detail_is_accepted():
    failure = {
        "url": "https://failed.test/a",
        "code": "PROVIDER_TIMEOUT",
        "detail": "snapshot budget exceeded",
    }
    assert parse_saved_bundle(with_failures(failure))["failures"] == [failure]


@pytest.mark.parametrize(
    "failure",
    [
        {"url": "https://failed.test/a", "code": "EXTRACTION_ALL_FAILED"},
        {"url": "https://failed.test/a", "code": "provider_failed"},
        {"url": "https://failed.test/a", "code": None},
        {"url": "https://failed.test/a"},
        {"url": None, "code": "PROVIDER_FAILED"},
        {"url": "https://failed.test/a", "code": "PROVIDER_FAILED", "detail": 5},
        {"url": "https://failed.test/a", "code": "PROVIDER_FAILED", "extra": "x"},
        "https://failed.test/a",
    ],
)
def test_unknown_or_malformed_failure_is_rejected(failure):
    with pytest.raises(ToolFailure) as caught:
        parse_saved_bundle(with_failures(failure))
    assert caught.value.code == "SOURCE_BUNDLE_INVALID"
