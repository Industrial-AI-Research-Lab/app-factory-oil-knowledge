
from pathlib import Path
import json
import logging
import re

from .config import (
    E_DOWNLOAD_FAILED,
    E_INTERNAL,
    E_UPLOAD_FAILED,
    ERROR_CODES,
    FETCH_TIMEOUT_SECONDS,
)
from .errors import S3_ERROR_CODES, ServiceError
from mcp_transport.isolated_process import log_cleanup, remaining, run_isolated
from .models import UploadResult
from .runtime_limits import process_slots

logger = logging.getLogger(__name__)


def run_pipeline(request, deadline):
    try:
        raw = run_isolated(
            Path(__file__).with_name("pipeline_worker.py"),
            {
                "csv_url": request.csv_url,
                "timeout": min(FETCH_TIMEOUT_SECONDS, remaining(deadline)),
            },
            deadline,
            100_000,
            slots=process_slots(),
        )
        response = json.loads(raw)
        log_cleanup(response)
    except TimeoutError as exc:
        code = (
            E_UPLOAD_FAILED
            if getattr(exc, "stage", None) == "upload"
            else E_DOWNLOAD_FAILED
        )
        if code == E_UPLOAD_FAILED:
            raise RuntimeError(code) from None
        raise ServiceError(f"{code}: operation deadline exceeded") from None
    except Exception as exc:  # noqa: BLE001 - redact unexpected worker and decoding failures
        logger.warning("[WORKS_CSV][UPLOAD] step=worker_output error_type=%s -- worker output rejected", type(exc).__name__)
        raise RuntimeError(E_INTERNAL) from None
    if "error" in response:
        code = response["error"]
        if code not in ERROR_CODES:
            raise RuntimeError(E_INTERNAL)
        stage, kind = response.get("stage", "pipeline"), response.get(
            "error_type", "unknown"
        )
        if stage not in ("pipeline", "client", "put", "presign", "key", "env", "encode", "config", "content", "download"):
            stage = "pipeline"
        if not isinstance(kind, str):
            kind = "unknown"
        name, separator, service_code = kind.partition(":")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name) or (separator and (name != "ClientError" or service_code not in S3_ERROR_CODES)):
            kind = "unknown"
        logger.warning(
            "[WORKS_CSV][UPLOAD] step=%s error_type=%s code=%s -- pipeline failed",
            stage,
            kind,
            code,
        )
        reason = response.get("reason")
        if reason in ("invalid_prefix", "missing_bucket", "bucket_not_allowlisted", "invalid_type", "payload_too_large"):
            logger.warning("[WORKS_CSV][UPLOAD] step=%s reason=%s -- upload refused", stage, reason)
        if response.get("validation"):
            raise ServiceError(code)
        raise RuntimeError(code)
    try:
        return UploadResult.model_validate(response["result"])
    except Exception:  # noqa: BLE001 - redact invalid worker output
        raise RuntimeError(E_INTERNAL) from None
