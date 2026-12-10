"""Choice of one option from a fixed list over HTTP: by the Jev API, or by a chat gateway if the settings select it.

The answer is the chosen key with a confidence. Query text, key and response body are never logged.
"""

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .config import RuntimeSettings
from .jev_transport import post as isolated_post

__all__ = ("ChoiceResult", "HttpChoice", "JevChoice", "NONE_KEY", "TypedChoice", "build_typed_chooser", "valid_confidence")

logger = logging.getLogger(__name__)

NONE_KEY = "none"
_QUESTION = "match"
_RETRY_STATUS = frozenset({429, 502, 503, 504, 529})
_MAX_WAIT_SECONDS = 10.0


@dataclass(frozen=True)
class ChoiceResult:
    choice: str
    confidence: float
    probabilities: dict[str, float]


class TypedChoice(Protocol):
    def choose(
        self, query: str, options: dict[str, str], instructions: str, deadline: float | None = None
    ) -> ChoiceResult:
        """Pick one key of options; options must contain NONE_KEY. `deadline` is a `time.monotonic()` instant."""
        ...


def valid_confidence(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0.0 <= value <= 1.0


def _failed(reason: str, *, status: int | None = None, error_type: str | None = None) -> ValueError:
    # The log and the error carry only tokens: no query text, key or response body.
    if reason == "budget":  # the end of the budget is not a failure of the service
        logger.info("[SEMANTIC_GRAPH][JEV] reason=budget -- choice stopped at the end of the budget")
    else:
        logger.error(
            "[SEMANTIC_GRAPH][JEV] reason=%s status=%s error_type=%s -- typed choice failed",
            reason,
            status,
            error_type,
        )
    return ValueError("E_GRAPH_CHOICE_FAILED")


class HttpChoice:
    """One POST per choice; a subclass gives the path, the body and the reading of the answer. On 429, 502, 503, 504 or 529 retries up to max_retries times, waiting retry-after
    or 2 ** attempt seconds, at most 10. Any other failure raises E_GRAPH_CHOICE_FAILED.

    The exchange goes through `post`, by default the isolated transport (`jev_transport.post`), which bounds DNS,
    connection and streamed body by the timeout. The only injectable seam is `post`; no `requests.Session` is accepted.
    With a `deadline` (a `time.monotonic()` instant) no request starts or runs past it; a retry that would not finish
    before it is skipped, so the retries share the caller's budget.
    """

    path: str

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str,
        model: str,
        timeout: float,
        post: Callable = isolated_post,
        max_retries: int = 2,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        self._key, self._model, self._timeout = api_key, model, timeout
        self._url = f"{base_url.rstrip('/')}{self.path}"
        self._post = post
        self._max_retries, self._sleep, self._clock = max_retries, sleep, clock

    def choose(
        self, query: str, options: dict[str, str], instructions: str, deadline: float | None = None
    ) -> ChoiceResult:
        body = self._body(query, options, instructions)
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        for attempt in range(self._max_retries + 1):
            timeout = self._timeout
            if deadline is not None:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    raise _failed("budget")
                timeout = min(timeout, remaining)
            try:
                response = self._post(self._url, json=body, headers=headers, timeout=timeout)
            except (OSError, TimeoutError, RuntimeError, ValueError) as exc:
                raise _failed("transport", error_type=type(exc).__name__) from None
            if deadline is not None and self._clock() >= deadline:
                raise _failed("budget")
            if response.status_code in _RETRY_STATUS and attempt < self._max_retries:
                try:
                    wait = float(response.headers.get("retry-after", 2**attempt))
                except (TypeError, ValueError):
                    wait = float(2**attempt)
                wait = min(max(wait, 0.0), _MAX_WAIT_SECONDS)
                if deadline is not None and self._clock() + wait >= deadline:
                    break  # the retry would start after the budget: report the status that was answered
                self._sleep(wait)
                continue
            break
        if not 200 <= response.status_code < 300:
            raise _failed("http", status=response.status_code)
        try:
            return self._parse(response.json(), options)
        except (ValueError, TypeError, AttributeError, LookupError):
            raise _failed("malformed") from None


class JevChoice(HttpChoice):
    path = "/v1/systemone"

    def _body(self, query: str, options: dict[str, str], instructions: str) -> dict:
        return {
            "state": query,
            "model": self._model,
            "questions": {_QUESTION: {"type": "choice", "instructions": instructions, "criteria": options}},
        }

    @staticmethod
    def _parse(data, options: dict[str, str]) -> ChoiceResult:
        # Accepted shapes: {"answers": {"match": answer}}, {"match": answer} or the answer itself.
        answer = data.get("answers", data)
        answer = answer.get(_QUESTION, answer)
        choice, confidence = answer["choice"], answer["confidence"]
        probabilities = {key: float(value) for key, value in answer["probabilities"].items()}
        if choice not in options or not valid_confidence(confidence):
            raise ValueError("invalid answer")
        if any(not math.isfinite(v) for v in probabilities.values()):
            raise ValueError("invalid answer")
        return ChoiceResult(choice=choice, confidence=float(confidence), probabilities=probabilities)


def build_typed_chooser(settings: RuntimeSettings, *, post: Callable = isolated_post) -> TypedChoice:
    if settings.choice_api == "chat":
        from .chat_choice import ChatChoice

        return ChatChoice(
            settings.chat_api_key.get_secret_value(),
            base_url=settings.chat_base_url,
            model=settings.chat_model,
            timeout=settings.jev_timeout_seconds,
            post=post,
        )
    return JevChoice(
        settings.typesafe_api_key.get_secret_value(),
        base_url=settings.typesafe_base_url,
        model=settings.jev_model,
        timeout=settings.jev_timeout_seconds,
        post=post,
    )
