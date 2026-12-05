"""Smoke test: start the server over stdio like an MCP client does. Needs no valid API key."""

import asyncio
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport

SERVER = Path(__file__).parent.parent / "server.py"


async def list_tools() -> dict:
    # Only the API key: stdio mode must not need any of the HTTP settings
    transport = PythonStdioTransport(SERVER, env={"GEMINI_API_KEY": "dummy"})
    async with Client(transport) as client:
        return {tool.name: tool for tool in await client.list_tools()}


def test_tools_are_listed():
    tools = asyncio.run(list_tools())

    assert set(tools) == {"research", "research_url"}
    assert tools["research"].input_schema["required"] == ["query"]
    assert tools["research_url"].input_schema["required"] == ["url"]
    assert tools["research"].input_schema["properties"]["detail"]["enum"] == ["low", "normal", "high"]
