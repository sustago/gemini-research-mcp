"""HTTP mode: the endpoint is protected, health and OAuth discovery are public. No network access."""

import fastmcp
import pytest
from starlette.testclient import TestClient

import server

SETTINGS_ENV = {
    "PUBLIC_BASE_URL": "https://h.example/",
    "GITHUB_CLIENT_ID": "client-id",
    "GITHUB_CLIENT_SECRET": "client-secret",
    "JWT_SIGNING_KEY": "k" * 48,
    "ALLOWED_GITHUB_USERS": "someone",
}

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Keep the encrypted login store out of the developer's home directory
    monkeypatch.setattr(fastmcp.settings, "home", tmp_path)
    app = server.create_app(server.load_http_settings(SETTINGS_ENV))
    with TestClient(app, base_url="https://h.example") as test_client:
        yield test_client


def test_health_is_public(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_mcp_requires_token(client):
    response = client.post(
        "/mcp", json=INITIALIZE, headers={"Accept": "application/json, text/event-stream"}
    )

    assert response.status_code == 401
    assert "www-authenticate" in response.headers


def test_oauth_metadata_uses_base_url(client):
    metadata = client.get("/.well-known/oauth-authorization-server").json()

    assert metadata["registration_endpoint"] == "https://h.example/register"
    endpoints = [value for key, value in metadata.items() if key.endswith("endpoint")]
    assert endpoints
    assert all("//" not in endpoint.removeprefix("https://") for endpoint in endpoints)


def test_register_is_rate_limited(client):
    registration = {"redirect_uris": ["http://127.0.0.1:9999/callback"], "token_endpoint_auth_method": "none"}

    statuses = [
        client.post("/register", json=registration).status_code
        for _ in range(server.REGISTRATIONS_PER_HOUR + 1)
    ]

    assert statuses[:-1] == [201] * server.REGISTRATIONS_PER_HOUR
    assert statuses[-1] == 429
