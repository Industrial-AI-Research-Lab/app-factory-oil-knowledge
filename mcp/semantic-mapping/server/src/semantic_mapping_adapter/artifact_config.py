"""Environment-only S3 delivery configuration; no clients or I/O at import time."""

import re
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ArtifactSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    bucket: str = Field(alias="SEMANTIC_ARTIFACT_BUCKET")
    prefix: str = Field(default="semantic-mapping", alias="SEMANTIC_ARTIFACT_PREFIX")
    endpoint: str | None = Field(default=None, alias="AWS_ENDPOINT_URL")
    region: str = Field(default="us-east-1", alias="AWS_DEFAULT_REGION", min_length=1)
    access_key: SecretStr | None = Field(default=None, alias="AWS_ACCESS_KEY_ID")
    secret_key: SecretStr | None = Field(default=None, alias="AWS_SECRET_ACCESS_KEY")
    session_token: SecretStr | None = Field(default=None, alias="AWS_SESSION_TOKEN")
    read_timeout: int = Field(default=15, ge=1, le=120, alias="SEMANTIC_S3_READ_TIMEOUT")
    max_bytes: int = Field(default=10_000_000, ge=1024, le=10_000_000, alias="SEMANTIC_ARTIFACT_MAX_BYTES")

    @field_validator("endpoint", "access_key", "secret_key", "session_token", mode="before")
    @classmethod
    def _empty_optional(cls, value):
        return None if value == "" else value

    @field_validator("bucket")
    @classmethod
    def _bucket(cls, value: str) -> str:
        if re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", value) is None:
            raise ValueError("invalid artifact bucket")
        if ".." in value or ".-" in value or "-." in value:
            raise ValueError("invalid artifact bucket")
        return value

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9_/.-]{1,200}", value) is None:
            raise ValueError("invalid artifact prefix")
        if any(part in ("", ".", "..") for part in value.split("/")):
            raise ValueError("invalid artifact prefix")
        return value

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                parts = urlsplit(value)
                port = parts.port
            except ValueError:
                raise ValueError("invalid S3 endpoint") from None
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or parts.username
                or parts.password
                or parts.query
                or parts.fragment
                or parts.path not in ("", "/")
                or (port is not None and port == 0)
            ):
                raise ValueError("invalid S3 endpoint")
        return value

    @model_validator(mode="after")
    def _credentials(self) -> "ArtifactSettings":
        if (self.access_key is None) != (self.secret_key is None):
            raise ValueError("both S3 credential fields are required together")
        if self.session_token is not None and self.access_key is None:
            raise ValueError("session token requires explicit credentials")
        return self


def load_artifact_settings() -> ArtifactSettings:
    return ArtifactSettings()
