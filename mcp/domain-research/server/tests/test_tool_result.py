from dataclasses import dataclass

import pytest
from pydantic import BaseModel

from app.errors import ToolFailure
from app.tool_result import failure_answer, tool_result


@dataclass(frozen=True)
class Done:
    sha256: str


class Partial(BaseModel):
    status: str = "partial"
    request_id: str = "own"


async def returning(value):
    return value


async def failing(failure):
    raise failure


@pytest.mark.asyncio
async def test_dataclass_result_becomes_an_ok_answer_with_the_request_id():
    assert await tool_result(returning(Done("abc")), request_id="r1") == {
        "status": "ok",
        "request_id": "r1",
        "sha256": "abc",
    }


@pytest.mark.asyncio
async def test_model_result_keeps_its_own_status_and_request_id():
    assert await tool_result(returning(Partial()), request_id="r1") == {
        "status": "partial",
        "request_id": "own",
    }


@pytest.mark.asyncio
async def test_failure_becomes_an_error_answer_with_the_request_id():
    failure = ToolFailure("INPUT_INVALID", "bad", path="$.a")

    assert await tool_result(failing(failure), request_id="r1") == {
        "status": "error",
        "error": {"code": "INPUT_INVALID", "message": "bad", "path": "$.a"},
        "request_id": "r1",
    }


@pytest.mark.asyncio
async def test_answers_without_a_request_id_carry_none():
    assert await tool_result(returning(Done("abc"))) == {
        "status": "ok",
        "sha256": "abc",
    }
    assert "request_id" not in failure_answer(ToolFailure("X", "y"))


@pytest.mark.asyncio
async def test_other_exceptions_are_not_turned_into_answers():
    with pytest.raises(ValueError):
        await tool_result(failing(ValueError("defect")), request_id="r1")
