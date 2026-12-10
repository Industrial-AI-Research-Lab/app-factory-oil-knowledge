import pytest
from fastmcp import Client

from app.server import mcp

STORAGE_READERS = {
    "inspect_collection",
    "read_document_fragments",
    "read_ontology",
    "search_documents",
}
UPLOAD_ARGUMENTS = {"upload_url", "result_upload_url"}


async def _tools():
    async with Client(mcp) as client:
        return {tool.name: tool for tool in await client.list_tools()}


def _read_only(tool) -> bool:
    return bool(tool.annotations and tool.annotations.readOnlyHint)


@pytest.mark.asyncio
async def test_storage_readers_advertise_read_only():
    tools = await _tools()

    assert {name for name in STORAGE_READERS if _read_only(tools[name])} == (
        STORAGE_READERS
    )


@pytest.mark.asyncio
async def test_a_tool_that_uploads_never_advertises_read_only():
    tools = await _tools()

    uploaders = {
        name
        for name, tool in tools.items()
        if UPLOAD_ARGUMENTS & set(tool.inputSchema.get("properties", {}))
    }

    assert uploaders
    assert {name for name in uploaders if _read_only(tools[name])} == set()
