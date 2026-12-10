"""Discovery smoke: initialize and list tools over Streamable HTTP.

Requires exactly `map_project_graph`. Performs no business tool calls and
sends no input payloads or secrets; only `initialize` plus `list_tools`.
"""

import argparse
import asyncio
import sys
from contextlib import AsyncExitStack

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

DEFAULT_URL = "http://127.0.0.1:18085/mcp"
EXPECTED_TOOLS = frozenset({"map_project_graph"})
_CONNECT_ATTEMPTS = 20
_CONNECT_SLEEP_S = 0.5


def parse_args(argv: list[str] | None = None) -> str:
    parser = argparse.ArgumentParser(prog="smoke")
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="Streamable HTTP MCP endpoint",
    )
    return parser.parse_args(argv).url


async def _run_once(url: str) -> None:
    async with AsyncExitStack() as stack:
        read, write, _ = await stack.enter_async_context(streamablehttp_client(url, timeout=30.0))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()

        listed = await session.list_tools()
        names = {t.name for t in listed.tools}
        if names != EXPECTED_TOOLS:
            raise SystemExit(f"tool mismatch; expected={sorted(EXPECTED_TOOLS)} " f"actual={sorted(names)}")

    print(
        "smoke_ok streamable-http discovery "
        "tools=map_project_graph"
    )


async def _run(url: str) -> None:
    last: BaseException | None = None
    for _ in range(_CONNECT_ATTEMPTS):
        try:
            await _run_once(url)
            return
        except SystemExit:
            raise
        except Exception as exc:
            last = exc
            await asyncio.sleep(_CONNECT_SLEEP_S)
    assert last is not None
    raise last


def main(argv: list[str] | None = None) -> None:
    try:
        asyncio.run(_run(parse_args(argv)))
    except Exception as exc:
        print(f"smoke_failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
