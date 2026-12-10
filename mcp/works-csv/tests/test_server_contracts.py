
import asyncio
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_mcp.server as srv  # noqa: E402


EXPECTED_TOOLS = (
    "works_csv_normalize_inline",
    "works_csv_write_normalized",
    "works_csv_download_normalize_upload",
)


def _announced() -> dict:
    return {tool.name: tool for tool in asyncio.run(srv.mcp.list_tools())}


def test_the_announced_tools_and_their_arguments():
    tools = _announced()
    assert set(tools) == set(EXPECTED_TOOLS)
    normalize = tools["works_csv_normalize_inline"].inputSchema
    assert normalize["required"] == ["content"] and normalize["properties"]["delimiter"]["default"] == "auto"
    write = tools["works_csv_write_normalized"].inputSchema
    assert write["required"] == ["rows"] and write["properties"]["delimiter"]["default"] == ";"
    assert tools["works_csv_download_normalize_upload"].inputSchema["required"] == ["csv_url"]


def test_the_server_listens_on_the_documented_address():
    assert (srv.HOST, srv.PORT, srv.MCP_PATH) == ("0.0.0.0", 8080, "/mcp") and srv.mcp.name == "works-csv"


def test_the_entry_point_accepts_only_streamable_http(monkeypatch):
    seen: list = []
    monkeypatch.setattr(srv.mcp, "run", lambda transport=None, **kw: seen.append(transport))
    srv.main([])
    srv.main(["--transport", "streamable-http"])
    assert seen == ["streamable-http", "streamable-http"]
    for other in ("sse", "stdio"):
        with pytest.raises(SystemExit):
            srv.main(["--transport", other])


def _unwrap(fn):
    return getattr(fn, "fn", fn)


def _call(fn):
    """Call a tool function synchronously: the download tool is a coroutine (its I/O runs in a worker thread)."""
    inner = _unwrap(fn)

    def run(*args, **kwargs):
        result = inner(*args, **kwargs)
        return asyncio.run(result) if inspect.iscoroutine(result) else result

    return run


def test_normalize_exact_delegation_and_direct_return(monkeypatch):
    sentinel = object()
    seen: dict = {}

    def fake(content, delimiter):
        seen.update({"content": content, "delimiter": delimiter})
        return sentinel

    monkeypatch.setattr(srv, "_works_csv_normalize_inline", fake)
    content = "activity_id;activity_name\nx;y"
    out = _unwrap(srv.works_csv_normalize_inline)(content, "auto")
    assert out is sentinel
    assert seen == {"content": content, "delimiter": "auto"}


def test_write_exact_delegation_and_direct_return(monkeypatch):
    sentinel = object()
    seen: dict = {}

    def fake(rows, delimiter, *, spreadsheet_safe=False):
        seen.update({"rows": rows, "delimiter": delimiter})
        return sentinel

    monkeypatch.setattr(srv, "_works_csv_write_normalized", fake)
    rows = ["row-sentinel"]
    out = _unwrap(srv.works_csv_write_normalized)(rows, ";")  # type: ignore[arg-type]
    assert out is sentinel
    assert seen["delimiter"] == ";"
    assert seen["rows"] == rows


def test_download_admission_queues_when_slots_exhausted(monkeypatch):
    import threading

    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", lambda req, **kwargs: "DONE")
    for _ in range(srv._DOWNLOAD_SLOT_COUNT):
        assert srv._DOWNLOAD_SLOTS.acquire(blocking=False)
    try:
        done: list = []
        thread = threading.Thread(
            target=lambda: done.append(_call(srv.works_csv_download_normalize_upload)("https://allowed.invalid/a.csv"))
        )
        thread.start()
        thread.join(timeout=2)
        assert not done, "call must wait for a free slot"
    finally:
        for _ in range(srv._DOWNLOAD_SLOT_COUNT):
            srv._DOWNLOAD_SLOTS.release()
    thread.join(timeout=5)
    assert done == ["DONE"]


def test_download_error_mapping(monkeypatch):
    with pytest.raises(ValueError, match="E_URL_INVALID"):
        _call(srv.works_csv_download_normalize_upload)("http://x/a.csv")

    class _Boom(Exception):
        pass

    monkeypatch.setattr(
        srv, "_works_csv_download_normalize_upload", lambda req, **kwargs: (_ for _ in ()).throw(ValueError("E_LIMIT_ROWS: x"))
    )
    with pytest.raises(ValueError, match="E_LIMIT_ROWS"):
        _call(srv.works_csv_download_normalize_upload)("https://allowed.invalid/a.csv")
    monkeypatch.setattr(
        srv, "_works_csv_download_normalize_upload", lambda req, **kwargs: (_ for _ in ()).throw(RuntimeError("E_UPLOAD_FAILED"))
    )
    with pytest.raises(RuntimeError, match="E_UPLOAD_FAILED"):
        _call(srv.works_csv_download_normalize_upload)("https://allowed.invalid/a.csv")
    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", lambda req, **kwargs: (_ for _ in ()).throw(_Boom("secret")))
    with pytest.raises(RuntimeError, match="E_INTERNAL") as exc:
        _call(srv.works_csv_download_normalize_upload)("https://allowed.invalid/a.csv")
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    "port,expected",
    [
        ("abc", 8080),
        ("", 8080),
        ("0", 8080),
        ("-1", 8080),
        ("99999", 8080),
        ("18081", 18081),
        ("1", 1),
        ("65535", 65535),
    ],
)
def test_port_env_parsing(monkeypatch, port, expected):
    import importlib

    monkeypatch.setenv("PORT", port)
    reloaded = importlib.reload(srv)
    try:
        assert reloaded.PORT == expected
    finally:
        monkeypatch.undo()
        importlib.reload(srv)


def test_a_slow_download_does_not_block_the_event_loop(monkeypatch):
    import time

    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", lambda req, **kwargs: time.sleep(1.0) or "DONE")
    tool = _unwrap(srv.works_csv_download_normalize_upload)

    async def scenario():
        ticks = 0
        call = asyncio.ensure_future(tool("https://allowed.invalid/a.csv"))
        while not call.done():
            await asyncio.sleep(0.02)
            ticks += 1
        assert await call == "DONE"
        return ticks

    # Counted, not timed: a fixed time limit on the longest gap is flaky under load, so count how often the loop ticks
    # while the download runs.
    assert asyncio.run(scenario()) >= 5, "the event loop was blocked while the download ran"
