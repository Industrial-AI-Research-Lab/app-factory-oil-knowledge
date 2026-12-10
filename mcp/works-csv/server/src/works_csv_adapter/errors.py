
__all__ = ("CsvDomainError", "ServiceError", "domain_error")

S3_ERROR_CODES = frozenset({
    "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "NoSuchBucket", "NoSuchKey", "403", "404",
})


def exception_kind(exc: BaseException) -> str:
    """A class and an allowlisted S3 code, never the provider's message or request details."""
    kind = type(exc).__name__
    # boto3 can generate subclasses named after the service code.
    if any(base.__name__ == "ClientError" and base.__module__ == "botocore.exceptions" for base in type(exc).__mro__):
        kind = "ClientError"
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code") if isinstance(error, dict) else None
    return f"{kind}:{code}" if kind == "ClientError" and isinstance(code, str) and code in S3_ERROR_CODES else kind


class CsvDomainError(ValueError):
    """A safe, already-classified CSV boundary failure. `error_type` names the underlying exception class, if any."""

    error_type: str | None = None


class ServiceError(ValueError):
    """Service-owned domain failure with ValueError semantics."""


def domain_error(code: str, hint: str, *, error_type: str | None = None) -> CsvDomainError:
    """Build a safe classified error without URLs, bodies, or exception text; `error_type` is a class name only."""
    error = CsvDomainError(f"{code}: {hint}")
    error.error_type = error_type
    return error
