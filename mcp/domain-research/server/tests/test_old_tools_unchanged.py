import hashlib
import json

import pytest
from app.server import mcp
from fastmcp import Client

# The calculator tool and the web tools other than read_web_snapshot are left
# out: their schemas change together with the workflows that call them.
UNCHANGED_TOOLS = {
    "build_collection": "b8298ae0916c138262614d8fb1a12518c6a478f5042757681962d5d949ebe821",
    "index_documents": "eb9cb4d6131ed4fdb2054fd335188accd1d16d85e4e69e0fbe4aa6b7747a4ab9",
    "inspect_collection": "9b347ef6613e991fe8bcc2c6a0e208159539412ddae5c0ce3206f494dd723e01",
    "query_collection": "88ee71fd7c95483a027a6ccdbba6a4da316e713cdb3065d52c5a058fff637b24",
    "read_document_fragments": "394592100a0f7d7a88bc96be6686b758d762c087cc760c1d44c28cfd96d13835",
    "read_ontology": "e0d561353eef103313ca24aa2835713039695f968c00d16467aa955d2eb4e059",
    "read_web_snapshot": "4e73a4ab004df40c558084865978de29907935dac294c3ca398855148c4712ee",
    "search_documents": "5e0bd9371538f1e633f106cd39b65e30ad1e3a04de3615cded5de3f4c2fb389a",
    "validate_fact_batch": "d02e99bbf762b5aab9eac6dbef06eb46cd0c8437a46e7346d4039a81bd87dc11",
    "validate_ontology": "6541fbb2672233a5e92ae2c3d176aece839c9431cb8409135361d521b9656f41",
}


def advertised_sha256(tool):
    advertised = {
        "description": tool.description,
        "inputSchema": tool.inputSchema,
        "outputSchema": tool.outputSchema,
    }
    text = json.dumps(
        advertised, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_knowledge_and_read_tools_advertise_their_pinned_schemas():
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}

    assert {
        name: advertised_sha256(tools[name]) for name in UNCHANGED_TOOLS
    } == UNCHANGED_TOOLS
