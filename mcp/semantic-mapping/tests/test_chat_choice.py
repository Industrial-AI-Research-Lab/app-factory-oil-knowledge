
import json
import logging

import pytest
from pydantic import ValidationError

from semantic_mapping_adapter.chat_choice import ChatChoice
from semantic_mapping_adapter.config import RuntimeSettings
from semantic_mapping_adapter.typed_choice import JevChoice, NONE_KEY, build_typed_chooser
from semantic_mapping_adapter.worker_settings import worker_settings

KEY, QUERY = "sk-test-secret", "Project work: Weld pipe (unit: m)."
OPTIONS = {"c1": "Pipe welding | unit: m", "c2": "Pipe laying | unit: m", NONE_KEY: "None of the candidates"}
CHAT = {
    "SEMANTIC_NORMATIVE_CATALOG": "/catalog.json", "SEMANTIC_CHOICE_API": "chat", "CHAT_API_KEY": KEY,
    "CHAT_BASE_URL": "https://gateway.test/v1/", "CHAT_MODEL": "openrouter/vendor/model",
}


class Response:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        return self._body


class Session:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def post(self, url, json, headers, timeout):
        self.requests.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return self.responses.pop(0)


def answered(content):
    return Response(body={"choices": [{"message": {"content": content}}]})


def ask(session):
    chooser = ChatChoice(
        KEY, base_url="https://gateway.test/v1/", model="openrouter/vendor/model", timeout=7, post=session.post,
        sleep=lambda seconds: None,
    )
    return chooser.choose(QUERY, OPTIONS, "Pick one")


def test_the_request_restricts_the_answer_to_the_option_keys():
    session = Session(answered('{"choice": "c1", "confidence": 0.9}'))
    result = ask(session)
    (request,) = session.requests
    assert request["url"] == "https://gateway.test/v1/chat/completions"
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    assert request["json"]["model"] == "openrouter/vendor/model"
    assert request["json"]["temperature"] == 0
    assert request["json"]["max_tokens"] == 4096
    schema = request["json"]["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["properties"]["choice"]["enum"] == ["c1", "c2", NONE_KEY]
    prompt = request["json"]["messages"][-1]["content"]
    assert all(text in prompt for text in ("Pick one", QUERY, "c1: Pipe welding | unit: m", "none: None of the candidates"))
    assert (result.choice, result.confidence) == ("c1", 0.9)


@pytest.mark.parametrize("confidence", [0, 0.0, 1, 1.0])
def test_the_bounds_of_confidence_are_accepted(confidence):
    assert ask(Session(answered(json.dumps({"choice": NONE_KEY, "confidence": confidence})))).confidence == confidence


@pytest.mark.parametrize(
    "fenced",
    [
        '```json\n{"choice": "c1", "confidence": 0.92}\n```',
        '  ```JSON\r\n{"choice": "c1", "confidence": 0.92}\r\n```  ',
        '```\n{"choice": "c1", "confidence": 0.92}\n```',
    ],
)
def test_outer_markdown_code_fences_are_stripped_before_parsing(fenced):
    result = ask(Session(answered(fenced)))
    assert (result.choice, result.confidence) == ("c1", 0.92)


@pytest.mark.parametrize(
    "reply",
    [
        Response(401),
        Response(body=None),
        Response(body=[]),
        Response(body={}),
        Response(body={"choices": []}),
        Response(body={"choices": [{"message": {}}]}),
        answered(None),
        answered(""),
        answered("c1"),
        answered("[]"),
        answered('{"choice": "c1"}'),
        answered('{"choice": "c9", "confidence": 0.9}'),
        answered('{"choice": ["c1"], "confidence": 0.9}'),
        answered('{"choice": "c1", "confidence": true}'),
        answered('{"choice": "c1", "confidence": "0.9"}'),
        answered('{"choice": "c1", "confidence": 1.01}'),
        answered('{"choice": "c1", "confidence": -0.01}'),
        answered('{"choice": "c1", "confidence": NaN}'),
    ],
)
def test_any_other_reply_is_one_safe_error(reply, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$") as refused:
        ask(Session(reply))
    assert refused.value.__cause__ is None
    assert KEY not in caplog.text + str(refused.value) and "Weld pipe" not in caplog.text


def test_a_busy_gateway_is_retried():
    session = Session(Response(429), answered('{"choice": "c2", "confidence": 0.9}'))
    assert ask(session).choice == "c2" and len(session.requests) == 2


def test_the_settings_select_the_chat_chooser_with_its_own_key():
    session = Session(answered('{"choice": "c1", "confidence": 0.9}'))
    chooser = build_typed_chooser(RuntimeSettings(**CHAT, TYPESAFE_API_KEY="jev-key"), post=session.post)
    chooser.choose(QUERY, OPTIONS, "Pick one")
    (request,) = session.requests
    assert request["url"] == "https://gateway.test/v1/chat/completions"
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"


def test_jev_stays_the_default():
    settings = RuntimeSettings(SEMANTIC_NORMATIVE_CATALOG="/catalog.json", TYPESAFE_API_KEY="jev-key")
    assert isinstance(build_typed_chooser(settings), JevChoice)


def test_the_chat_choice_does_not_need_a_jev_key():
    assert RuntimeSettings(**CHAT, TYPESAFE_API_KEY="").choice_api == "chat"


@pytest.mark.parametrize(
    "field,value",
    [
        ("SEMANTIC_CHOICE_API", "other"),
        ("CHAT_API_KEY", ""),
        ("CHAT_API_KEY", "  "),
        ("CHAT_BASE_URL", ""),
        ("CHAT_BASE_URL", "ftp://gateway.test"),
        ("CHAT_BASE_URL", "https://user:pw@gateway.test"),
        ("CHAT_MODEL", ""),
        ("CHAT_MODEL", " "),
    ],
)
def test_an_incomplete_chat_configuration_is_rejected(field, value):
    with pytest.raises(ValidationError):
        RuntimeSettings(**{**CHAT, field: value})


def test_the_worker_receives_the_chat_key_and_the_settings_hide_it():
    settings = RuntimeSettings(**CHAT)
    assert KEY not in repr(settings)
    assert RuntimeSettings(**worker_settings(settings)).chat_api_key.get_secret_value() == KEY


def test_a_rejected_configuration_does_not_show_the_keys():
    with pytest.raises(ValidationError) as refused:
        RuntimeSettings(**{**CHAT, "CHAT_MODEL": "", "TYPESAFE_API_KEY": "sk-jev-secret"})
    assert "CHAT_MODEL" in str(refused.value)
    assert KEY not in str(refused.value) and "sk-jev-secret" not in str(refused.value)
