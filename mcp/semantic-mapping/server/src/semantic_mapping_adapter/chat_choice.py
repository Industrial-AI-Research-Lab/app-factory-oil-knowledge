
import json

from .typed_choice import ChoiceResult, HttpChoice, valid_confidence

__all__ = ("ChatChoice",)

_MAX_TOKENS = 4096


def _unwrap_json(content: object) -> str:
    if not isinstance(content, str):
        raise TypeError("content must be text")
    stripped = content.strip()
    if stripped.startswith("```") and stripped.endswith("```") and len(stripped) >= 6:
        inner = stripped[3:-3].strip()
        if inner[:4].lower() == "json" and (len(inner) == 4 or inner[4] in " \t\r\n"):
            inner = inner[4:].strip()
        return inner
    return stripped


class ChatChoice(HttpChoice):
    """The confidence is what the model says about itself, not a calibrated probability like Jev's."""

    path = "/chat/completions"

    def _body(self, query: str, options: dict[str, str], instructions: str) -> dict:
        offered = "\n".join(f"{key}: {text}" for key, text in options.items())
        return {
            "model": self._model,
            "temperature": 0,
            "max_tokens": _MAX_TOKENS,
            "messages": [
                {
                    "role": "user",
                    "content": f"{instructions}\n\n{query}\n\nOptions:\n{offered}\n\n"
                    "Answer with the option key and your confidence from 0 to 1.",
                }
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "match",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["choice", "confidence"],
                        "properties": {
                            "choice": {"type": "string", "enum": list(options)},
                            "confidence": {"type": "number"},
                        },
                    },
                },
            },
        }

    @staticmethod
    def _parse(data, options: dict[str, str]) -> ChoiceResult:
        answer = json.loads(_unwrap_json(data["choices"][0]["message"]["content"]))
        if not isinstance(answer, dict):
            raise ValueError("invalid answer")
        choice, confidence = answer["choice"], answer["confidence"]
        if choice not in options or not valid_confidence(confidence):
            raise ValueError("invalid answer")
        return ChoiceResult(choice=choice, confidence=float(confidence), probabilities={choice: float(confidence)})
