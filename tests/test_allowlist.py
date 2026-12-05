"""End to end over HTTP: only GitHub logins on the allowlist get the tools.

The server runs in a thread on a free port. GitHub and Gemini are replaced by stubs, so no network
access is needed: a token's GitHub login comes from TOKENS, and research() gets a canned answer.
"""

import asyncio
import socket
import threading
import time

import fastmcp
import pytest
import uvicorn
from fastmcp import Client
from fastmcp.server.auth import AccessToken, OAuthProxy
from google.genai import types as genai_types

import server

TOKENS = {"allowed-token": "Alice", "stranger-token": "mallory"}


async def load_access_token(_self: OAuthProxy, token: str) -> AccessToken | None:
    login = TOKENS.get(token)
    if login is None:
        return None
    return AccessToken(token=token, client_id="test", scopes=["read:user"], claims={"login": login})


@pytest.fixture
def gemini_calls(monkeypatch) -> list[str]:
    calls: list[str] = []

    async def ask_gemini(prompt: str, _tool: genai_types.Tool) -> tuple[str, genai_types.Candidate]:
        calls.append(prompt)
        return "canned brief", genai_types.Candidate()

    monkeypatch.setattr(server, "ask_gemini", ask_gemini)
    return calls


@pytest.fixture
def url(tmp_path, monkeypatch, gemini_calls) -> str:
    monkeypatch.setattr(fastmcp.settings, "home", tmp_path)
    monkeypatch.setattr(OAuthProxy, "load_access_token", load_access_token)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    settings = server.load_http_settings(
        {
            "PUBLIC_BASE_URL": base_url,
            "GITHUB_CLIENT_ID": "client-id",
            "GITHUB_CLIENT_SECRET": "client-secret",
            "JWT_SIGNING_KEY": "k" * 48,
            "ALLOWED_GITHUB_USERS": "alice",
        }
    )
    http = uvicorn.Server(uvicorn.Config(server.create_app(settings), port=port, log_level="warning"))
    thread = threading.Thread(target=http.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not http.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"{base_url}/mcp"
    http.should_exit = True
    thread.join(timeout=5)


async def list_and_call(url: str, token: str) -> tuple[set[str], bool]:
    async with Client(url, auth=token) as client:
        tools = {tool.name for tool in await client.list_tools()}
        result = await client.call_tool("research", {"query": "anything"}, raise_on_error=False)
        return tools, result.is_error


def test_allowed_login_gets_the_tools(url, gemini_calls):
    tools, is_error = asyncio.run(list_and_call(url, "allowed-token"))

    assert tools == {"research", "research_url"}
    assert is_error is False
    assert len(gemini_calls) == 1


def test_other_login_sees_no_tools_and_cannot_call_them(url, gemini_calls):
    tools, is_error = asyncio.run(list_and_call(url, "stranger-token"))

    assert tools == set()
    assert is_error is True
    assert gemini_calls == []
