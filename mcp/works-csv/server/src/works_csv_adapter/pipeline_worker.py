
import json
import sys
from pathlib import Path


MAX_CAUSE_LENGTH = 64


def _cause_name(exc, domain_error_type):
    """The class name the parent may log: a domain error's underlying class, else the exception's own class.

    Only the class name leaves the worker; messages, arguments and attributes of other exceptions never do.
    """
    if isinstance(getattr(exc, "error_type", None), str):
        return exc.error_type[:MAX_CAUSE_LENGTH]
    return type(exc).__name__[:MAX_CAUSE_LENGTH]


def main():
    request = json.loads(sys.stdin.buffer.read())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from works_csv_adapter.bounded_body import capture_body_cleanup

    with capture_body_cleanup() as diagnostics:
        response = _run(request)
    response.update(diagnostics)
    sys.stdout.buffer.write(json.dumps(response).encode("utf-8"))


def _run(request):
    from works_csv_adapter.config import ERROR_CODES
    from works_csv_adapter.errors import CsvDomainError
    from works_csv_adapter.http_transport import PinnedHttpClient
    from works_csv_adapter.models import DownloadRequest
    from mcp_transport.s3_worker import create_client
    from works_csv_adapter.service import works_csv_download_normalize_upload

    client = None
    stage = "client"
    try:
        # Injected clients keep all I/O in this process, so no child escapes the supervisor's process group.
        client = create_client(max(0.001, request["timeout"]))
        stage = "pipeline"
        result = works_csv_download_normalize_upload(
            DownloadRequest(csv_url=request["csv_url"]),
            http_client=PinnedHttpClient(),
            s3_client=client,
            deadline=request["deadline"],
            progress=lambda stage: sys.stderr.write("__stage__=" + stage + "\n"),
        )
        response = {"result": result.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001 - redact dependency failures
        if stage == "client":
            code, validation = "E_DOWNLOAD_FAILED", True
        else:
            candidate = (
                str(exc).partition(":")[0]
                if isinstance(exc, (ValueError, RuntimeError))
                else ""
            )
            code = candidate if candidate in ERROR_CODES else "E_INTERNAL"
            validation = isinstance(exc, ValueError)
        response = {
            "error": code,
            "validation": validation,
            "stage": getattr(exc, "step", stage),
            "error_type": _cause_name(exc, CsvDomainError),
            "reason": getattr(exc, "reason", None),
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception as exc:  # noqa: BLE001 - preserve result
                response["cleanup_error_type"] = type(exc).__name__
    return response


if __name__ == "__main__":
    main()
