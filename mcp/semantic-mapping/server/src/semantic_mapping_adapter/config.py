"""Runtime configuration: `RuntimeSettings` and `load_runtime_settings`.

Nothing is read at import time; the environment is read only by an explicit `load_runtime_settings()`.
Secrets are `SecretStr` and stay out of reprs, logs and errors.
"""

from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = ["RuntimeSettings", "load_runtime_settings"]


class RuntimeSettings(BaseSettings):
    """Immutable settings; every field is bound to an explicit env name (`alias`)."""

    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=False,
        frozen=True,
        hide_input_in_errors=True,
    )

    normative_catalog: str = Field(
        ...,
        alias="SEMANTIC_NORMATIVE_CATALOG",
        min_length=1,
        description="Path of the normative-catalog/v1 file whose works are the reference works.",
    )

    choice_api: Literal["jev", "chat"] = Field(
        default="jev",
        alias="SEMANTIC_CHOICE_API",
        description="Who picks the reference work: Jev, or a chat model behind an OpenAI-compatible gateway.",
    )
    chat_api_key: SecretStr = Field(default=SecretStr(""), alias="CHAT_API_KEY", description="Gateway key of the chat choice.")
    chat_base_url: str = Field(default="", alias="CHAT_BASE_URL", description="Gateway base URL including /v1.")
    chat_model: str = Field(default="", alias="CHAT_MODEL", description="Model name as the gateway knows it.")

    typesafe_api_key: SecretStr = Field(default=SecretStr(""), alias="TYPESAFE_API_KEY", description="Jev API key.")
    typesafe_base_url: str = Field(
        default="https://api.typesafe.ai", alias="TYPESAFE_BASE_URL", min_length=1, description="Jev API base URL."
    )
    jev_model: str = Field(
        default="jev-1.13.0",
        alias="JEV_MODEL",
        min_length=1,
        description="Jev model name. The default is a pinned version; `*-latest` is a mutable alias set on purpose only.",
    )
    jev_min_confidence: float = Field(
        default=0.85, ge=0.0, le=1.0, alias="JEV_MIN_CONFIDENCE", description="Below this confidence a work stays unmapped."
    )
    jev_options_per_call: int = Field(
        default=24,
        ge=2,
        le=64,
        alias="JEV_OPTIONS_PER_CALL",
        description="Reference works offered in one call; more works of one unit are asked in rounds.",
    )
    jev_concurrency: int = Field(
        default=2,
        ge=1,
        le=8,
        alias="JEV_CONCURRENCY",
        description="Concurrent choice calls inside one mapping worker.",
    )
    jev_timeout_seconds: float = Field(
        default=15.0, ge=1.0, le=60.0, alias="JEV_TIMEOUT_SECONDS", description="Per-request Jev timeout."
    )
    jev_total_seconds: float = Field(
        default=300.0, ge=10.0, le=3600.0, alias="JEV_TOTAL_SECONDS",
        description="Budget of one project mapping; unfinished works stay unmapped.",
    )

    @field_validator("choice_api", mode="before")
    @classmethod
    def _unset_means_jev(cls, value: Any) -> Any:
        """Compose passes an unset variable as an empty one."""
        return "jev" if value == "" else value

    @field_validator("typesafe_base_url", "chat_base_url", mode="before")
    @classmethod
    def _validate_base_url(cls, value: Any, info: ValidationInfo) -> str:
        """An http(s) URL with a host and without credentials, query or fragment; the value is never echoed."""
        name = cls.model_fields[info.field_name].alias
        if value == "" and info.field_name == "chat_base_url":
            return value
        if not isinstance(value, str) or not value.startswith(("http://", "https://")):
            raise ValueError(f"{name} must use http:// or https://")
        try:
            parts = urlsplit(value)
            port = parts.port
        except ValueError:
            raise ValueError(f"{name} must use http:// or https://") from None
        if not parts.hostname or parts.username or parts.password or parts.fragment or parts.query or port == 0:
            raise ValueError(f"{name} must not include credentials, query or fragment")
        return value.rstrip("/")

    @model_validator(mode="after")
    def _require_the_selected_service(self) -> "RuntimeSettings":
        if self.choice_api == "jev":
            required = {"TYPESAFE_API_KEY": self.typesafe_api_key.get_secret_value()}
        else:
            required = {
                "CHAT_API_KEY": self.chat_api_key.get_secret_value(),
                "CHAT_BASE_URL": self.chat_base_url,
                "CHAT_MODEL": self.chat_model,
            }
        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            raise ValueError(f"{', '.join(missing)} must be set")
        return self


def load_runtime_settings() -> RuntimeSettings:
    return RuntimeSettings()
