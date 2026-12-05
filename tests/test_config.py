import asyncio

import pytest
from fastmcp.server.auth import AccessToken, AuthContext

import server

HTTP_ENV = {
    "PUBLIC_BASE_URL": "https://h.example/",
    "GITHUB_CLIENT_ID": "client-id",
    "GITHUB_CLIENT_SECRET": "client-secret",
    "JWT_SIGNING_KEY": "k" * 48,
    "ALLOWED_GITHUB_USERS": "octocat",
}


def test_parse_allowlist_normalizes():
    assert server.parse_allowlist(" octocat, Alice ,,") == frozenset({"octocat", "alice"})


def test_load_http_settings_complete():
    settings = server.load_http_settings(HTTP_ENV)

    assert settings.allowed_users == frozenset({"octocat"})
    assert settings.public_base_url == "https://h.example"
    assert settings.host == "0.0.0.0"
    assert settings.port == 8000


def test_load_http_settings_names_missing():
    with pytest.raises(server.ConfigError) as error:
        server.load_http_settings({"GEMINI_API_KEY": "dummy"})

    for name in HTTP_ENV:
        assert name in str(error.value)


def test_load_http_settings_rejects_empty_allowlist():
    with pytest.raises(server.ConfigError, match="ALLOWED_GITHUB_USERS"):
        server.load_http_settings({**HTTP_ENV, "ALLOWED_GITHUB_USERS": " , "})


def make_context(login: str | None) -> AuthContext:
    tool = asyncio.run(server.create_server().get_tool("research"))
    token = None
    if login is not None:
        token = AccessToken(token="t", client_id="c", scopes=[], claims={"login": login})
    return AuthContext(token=token, component=tool)


def test_login_check():
    check = server.github_login_check(frozenset({"alice"}))

    assert check(make_context("ALICE")) is True
    assert check(make_context("mallory")) is False
    assert check(make_context(None)) is False


def test_load_http_settings_rejects_short_signing_key():
    with pytest.raises(server.ConfigError, match="JWT_SIGNING_KEY"):
        server.load_http_settings({**HTTP_ENV, "JWT_SIGNING_KEY": "short"})


def test_github_login_asks_only_for_read_access():
    auth = server.create_server(server.load_http_settings(HTTP_ENV)).auth

    assert auth.required_scopes == ["read:user"]


def test_unused_client_registrations_expire():
    auth = server.create_server(server.load_http_settings(HTTP_ENV)).auth

    # Registration is unauthenticated; without a lifetime every registration stays on the volume
    assert auth._client_registration_ttl_seconds == server.REGISTRATION_TTL_SECONDS
