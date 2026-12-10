"""One bounded Jev exchange; keys, query text and response bodies never go to stderr."""

import json
import sys


def _close(resource, result, field):
    if resource is not None:
        try:
            resource.close()
        except Exception as exc:
            result[field] = type(exc).__name__[:64]


def main():
    import requests

    request = json.loads(sys.stdin.buffer.read())
    session = response = None
    result = {}
    stage = "request"
    try:
        session = requests.Session()
        response = session.post(
            request["url"], json=request["body"], headers=request["headers"],
            timeout=request["timeout"], stream=True, allow_redirects=False,
        )
        body = None
        stage = "body"
        if 200 <= response.status_code < 300:
            raw = bytearray()
            for chunk in response.iter_content(65536):
                if len(raw) + len(chunk) > 1_000_000:
                    raise ValueError("response limit")
                raw.extend(chunk)
            stage = "decode"
            body = json.loads(raw)
        result = {"status": response.status_code, "headers": {}, "body": body}
        retry = response.headers.get("retry-after")
        if retry is not None:
            result["headers"]["retry-after"] = retry[:100]
    except Exception as exc:
        kind = ("TimeoutError" if isinstance(exc, requests.Timeout) else
                "ConnectionError" if isinstance(exc, requests.ConnectionError) else
                "ValueError" if isinstance(exc, ValueError) else "RuntimeError")
        result = {"error": True, "stage": stage, "error_type": kind,
                  "status": response.status_code if response is not None else None}
    finally:
        _close(response, result, "body_cleanup_error_type")
        _close(session, result, "cleanup_error_type")
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
