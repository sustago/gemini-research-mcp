"""MCP server that delegates web research to Gemini (Google Search grounding, URL context).

Runs over stdio by default. With MCP_TRANSPORT=http it serves Streamable HTTP behind a GitHub login
that admits only the logins in ALLOWED_GITHUB_USERS.
"""

import asyncio
import os
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import uvicorn
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthCheck, AuthContext, OAuthProxy
from fastmcp.server.auth.providers.github import GitHubTokenVerifier
from fastmcp.server.middleware import AuthMiddleware
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# The .env next to this file is found regardless of the client's working directory
load_dotenv(Path(__file__).parent / ".env")

API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing: set it in the environment or run configure.py.")

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
gemini = genai.Client(api_key=API_KEY)

INSTRUCTIONS = (
    "You write research briefs for another AI assistant. State facts with dates, numbers and names "
    "where they matter, mark uncertainty or conflicting sources, and leave out opinions and filler. "
    "Keep to the requested length, shorter if the subject is simple."
)

Detail = Literal["low", "normal", "high"]
LENGTH = {"low": 300, "normal": 800, "high": 2000}

# Where MCP clients may be sent back after the login: claude.ai connectors (web, mobile, Desktop)
# and the loopback callbacks of locally running clients such as Claude Code
REDIRECT_URIS = [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "http://localhost:*",
    "http://127.0.0.1:*",
]

# Client registration needs no login and every registration is written to the volume. A cap per hour
# and a lifetime for registrations that never got a token keep strangers from filling it up.
REGISTRATIONS_PER_HOUR = 10
REGISTRATION_TTL_SECONDS = 7 * 24 * 3600

MIN_SIGNING_KEY_LENGTH = 32


async def ask_gemini(prompt: str, tool: genai_types.Tool) -> tuple[str, genai_types.Candidate]:
    try:
        response = await gemini.aio.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=genai_types.GenerateContentConfig(system_instruction=INSTRUCTIONS, tools=[tool]),
        )
    except genai_errors.APIError as e:
        raise ToolError(f"Gemini API error {e.code}: {e.message}") from e
    if not response.candidates:
        raise ToolError("Gemini returned no candidates.")
    candidate = response.candidates[0]
    if not response.text:
        raise ToolError(f"Gemini returned no text (finish reason: {candidate.finish_reason}).")
    return response.text, candidate


async def resolve(http: httpx.AsyncClient, url: str) -> str:
    """Follow one redirect hop of a grounding link; fall back to the link itself."""
    try:
        response = await http.head(url)
    except httpx.HTTPError:
        return url
    return response.headers.get("location", url) if response.is_redirect else url


async def source_list(candidate: genai_types.Candidate) -> str:
    """Markdown list of the grounding sources, with redirect links replaced by their targets."""
    chunks = candidate.grounding_metadata.grounding_chunks if candidate.grounding_metadata else None
    webs = [chunk.web for chunk in chunks or [] if chunk.web and chunk.web.uri]
    if not webs:
        return ""
    async with httpx.AsyncClient(timeout=5) as http:
        urls = await asyncio.gather(*(resolve(http, web.uri) for web in webs))
    titles: dict[str, str] = {}
    for web, url in zip(webs, urls, strict=True):
        titles.setdefault(url, web.title or url)
    return "\n\n**Sources:**\n" + "\n".join(f"- [{title}]({url})" for url, title in titles.items())


async def research(query: str, detail: Detail = "low") -> str:
    """Answer a question or brief a topic from a live Google search, with source links.

    Use for current events, recent releases, prices and anything that may postdate your training data.
    detail sets the length: low ≈ 300 words, normal ≈ 800, high ≈ 2000.
    """
    text, candidate = await ask_gemini(
        f"Search the web and write a brief of about {LENGTH[detail]} words on:\n\n{query}",
        genai_types.Tool(google_search=genai_types.GoogleSearch()),
    )
    return text + await source_list(candidate)


async def research_url(url: str, detail: Detail = "low") -> str:
    """Read a single web page and summarize it. Fails if the page cannot be retrieved.

    detail sets the length: low ≈ 300 words, normal ≈ 800, high ≈ 2000.
    """
    text, candidate = await ask_gemini(
        f"Read this page and summarize it in about {LENGTH[detail]} words:\n\n{url}",
        genai_types.Tool(url_context=genai_types.UrlContext()),
    )
    # Gemini answers even when the fetch failed, so check the retrieval status explicitly
    metadata = candidate.url_context_metadata.url_metadata if candidate.url_context_metadata else None
    statuses = [entry.url_retrieval_status for entry in metadata or []]
    if genai_types.UrlRetrievalStatus.URL_RETRIEVAL_STATUS_SUCCESS not in statuses:
        raise ToolError(f"Could not retrieve {url} (status: {statuses or 'unknown'}).")
    return text


class ConfigError(ValueError):
    """The environment does not describe a runnable server."""


@dataclass(frozen=True)
class HttpSettings:
    host: str
    port: int
    public_base_url: str
    github_client_id: str
    github_client_secret: str
    jwt_signing_key: str
    allowed_users: frozenset[str]


def parse_allowlist(raw: str) -> frozenset[str]:
    """GitHub logins from a comma-separated list. GitHub treats logins case-insensitively."""
    return frozenset(login.strip().lower() for login in raw.split(",") if login.strip())


def load_http_settings(env: Mapping[str, str]) -> HttpSettings:
    """Settings for HTTP mode. Refuses to run open: every login setting and an allowlist are required."""
    required = [
        "PUBLIC_BASE_URL",
        "GITHUB_CLIENT_ID",
        "GITHUB_CLIENT_SECRET",
        "JWT_SIGNING_KEY",
        "ALLOWED_GITHUB_USERS",
    ]
    missing = [name for name in required if not env.get(name, "").strip()]
    if missing:
        raise ConfigError(f"HTTP mode needs these environment variables: {', '.join(missing)}")
    if len(env["JWT_SIGNING_KEY"].strip()) < MIN_SIGNING_KEY_LENGTH:
        raise ConfigError(
            f"JWT_SIGNING_KEY must be at least {MIN_SIGNING_KEY_LENGTH} characters, "
            "e.g. from `openssl rand -base64 48`."
        )
    allowed_users = parse_allowlist(env["ALLOWED_GITHUB_USERS"])
    if not allowed_users:
        raise ConfigError("ALLOWED_GITHUB_USERS lists no GitHub login.")
    return HttpSettings(
        host=env.get("HOST", "0.0.0.0"),
        port=int(env.get("PORT", "8000")),
        public_base_url=env["PUBLIC_BASE_URL"].strip().rstrip("/"),
        github_client_id=env["GITHUB_CLIENT_ID"].strip(),
        github_client_secret=env["GITHUB_CLIENT_SECRET"].strip(),
        jwt_signing_key=env["JWT_SIGNING_KEY"].strip(),
        allowed_users=allowed_users,
    )


def github_login_check(allowed: frozenset[str]) -> AuthCheck:
    """Admit a request only if its GitHub login is on the allowlist."""

    def check(ctx: AuthContext) -> bool:
        if ctx.token is None:
            return False
        return str(ctx.token.claims.get("login") or "").lower() in allowed

    return check


async def health(_request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def create_server(http: HttpSettings | None = None) -> FastMCP:
    """The MCP server; with HTTP settings, behind GitHub login and the allowlist."""
    if http is None:
        mcp = FastMCP("gemini-research", version="1.0.0")
    else:
        # FastMCP's GitHubProvider, built by hand to set the registration lifetime it does not expose
        auth = OAuthProxy(
            upstream_authorization_endpoint="https://github.com/login/oauth/authorize",
            upstream_token_endpoint="https://github.com/login/oauth/access_token",
            upstream_client_id=http.github_client_id,
            upstream_client_secret=http.github_client_secret,
            # read:user is enough to learn the login. Every MCP request checks the GitHub token;
            # a short cache spares the GitHub API.
            token_verifier=GitHubTokenVerifier(required_scopes=["read:user"], cache_ttl_seconds=300),
            base_url=http.public_base_url,
            issuer_url=http.public_base_url,
            jwt_signing_key=http.jwt_signing_key,
            allowed_client_redirect_uris=REDIRECT_URIS,
            client_registration_ttl_seconds=REGISTRATION_TTL_SECONDS,
        )
        mcp = FastMCP(
            "gemini-research",
            version="1.0.0",
            auth=auth,
            middleware=[AuthMiddleware(auth=github_login_check(http.allowed_users))],
        )
        mcp.custom_route("/health", methods=["GET"])(health)
    mcp.tool(research)
    mcp.tool(research_url)
    return mcp


class RegistrationLimit:
    """Answers 429 once more than `per_hour` client registrations arrived within the last hour."""

    def __init__(self, app: ASGIApp, per_hour: int = REGISTRATIONS_PER_HOUR) -> None:
        self.app = app
        self.per_hour = per_hour
        self.recent: deque[float] = deque()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/register":
            now = time.monotonic()
            while self.recent and now - self.recent[0] >= 3600:
                self.recent.popleft()
            if len(self.recent) >= self.per_hour:
                retry_after = int(3600 - (now - self.recent[0])) + 1
                response = JSONResponse(
                    {"error": "too_many_requests", "error_description": "Too many client registrations."},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
                await response(scope, receive, send)
                return
            self.recent.append(now)
        await self.app(scope, receive, send)


def create_app(http: HttpSettings) -> Starlette:
    """The HTTP application: MCP endpoint, OAuth routes, health check and the registration cap."""
    return create_server(http).http_app(middleware=[Middleware(RegistrationLimit)])


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
    if transport == "stdio":
        create_server().run()
    elif transport == "http":
        settings = load_http_settings(os.environ)
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
    else:
        raise ConfigError(f"MCP_TRANSPORT must be 'stdio' or 'http', not {transport!r}.")


if __name__ == "__main__":
    main()
