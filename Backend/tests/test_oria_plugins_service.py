import base64
import os
from urllib.parse import parse_qs, urlparse

import pytest

os.environ.setdefault("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault(
    "SUPABASE_SERVICE_ROLE_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJzZXJ2aWNlX3JvbGUiLCJyb2xlIjoic2VydmljZV9yb2xlIn0.signature",
)

from app.services import oria_plugins_service as plugins


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch):
    monkeypatch.setenv(
        "ORIA_PLUGINS_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(b"p" * 32).decode("ascii"),
    )


def test_credentials_are_encrypted_and_round_trip():
    payload = {"access_token": "secret-token", "refresh_token": "secret-refresh"}
    aad = plugins._connection_aad("user-1", "google", "connection-1")

    encrypted = plugins._encrypt_json(payload, aad=aad)

    assert "secret-token" not in encrypted
    assert "secret-refresh" not in encrypted
    assert plugins._decrypt_json(encrypted, aad=aad) == payload


def test_encrypted_credentials_are_bound_to_user_provider_and_connection():
    payload = {"access_token": "secret-token"}
    encrypted = plugins._encrypt_json(
        payload,
        aad=plugins._connection_aad("user-1", "google", "connection-1"),
    )

    with pytest.raises(plugins.PluginCredentialError):
        plugins._decrypt_json(
            encrypted,
            aad=plugins._connection_aad("user-2", "google", "connection-1"),
        )


def test_random_nonce_produces_distinct_ciphertexts():
    payload = {"access_token": "same-token"}
    aad = plugins._connection_aad("user-1", "github", "connection-1")

    first = plugins._encrypt_json(payload, aad=aad)
    second = plugins._encrypt_json(payload, aad=aad)

    assert first != second
    assert plugins._decrypt_json(first, aad=aad) == payload
    assert plugins._decrypt_json(second, aad=aad) == payload


def test_invalid_encryption_key_is_rejected(monkeypatch):
    monkeypatch.setenv(
        "ORIA_PLUGINS_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(b"too-short").decode("ascii"),
    )

    with pytest.raises(plugins.PluginConfigurationError):
        plugins._encrypt_json({"token": "value"}, aad="test")


def test_google_oauth_requests_read_only_gmail_and_pkce(monkeypatch):
    saved = {}
    monkeypatch.setenv("ORIA_PLUGIN_GOOGLE_CLIENT_ID", "google-client")
    monkeypatch.setenv("ORIA_PLUGIN_GOOGLE_CLIENT_SECRET", "google-secret")
    monkeypatch.setenv(
        "ORIA_PLUGIN_GOOGLE_REDIRECT_URI",
        "https://api.example.com/plugins/oauth/google/callback",
    )
    monkeypatch.setattr(
        plugins,
        "_oauth_state_insert",
        lambda **kwargs: saved.update(kwargs),
    )

    url = plugins.create_oauth_authorization_url(
        user_id="user-1",
        provider="google",
    )
    query = parse_qs(urlparse(url).query)

    assert query["scope"] == [
        "openid email profile https://www.googleapis.com/auth/gmail.readonly"
    ]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == [saved["state"]]
    assert "gmail.send" not in query["scope"][0]


def test_github_oauth_does_not_request_broad_repo_scope(monkeypatch):
    saved = {}
    monkeypatch.setenv("ORIA_PLUGIN_GITHUB_CLIENT_ID", "github-client")
    monkeypatch.setenv("ORIA_PLUGIN_GITHUB_CLIENT_SECRET", "github-secret")
    monkeypatch.setenv(
        "ORIA_PLUGIN_GITHUB_REDIRECT_URI",
        "https://api.example.com/plugins/oauth/github/callback",
    )
    monkeypatch.setattr(
        plugins,
        "_oauth_state_insert",
        lambda **kwargs: saved.update(kwargs),
    )

    url = plugins.create_oauth_authorization_url(
        user_id="user-1",
        provider="github",
    )
    query = parse_qs(urlparse(url).query)

    assert query["scope"] == ["read:user user:email"]
    assert "repo" not in query["scope"][0].split()
    assert query["state"] == [saved["state"]]


def test_supabase_oauth_uses_pkce_and_platform_authorize_endpoint(monkeypatch):
    saved = {}
    monkeypatch.setenv("ORIA_PLUGIN_SUPABASE_CLIENT_ID", "supabase-client")
    monkeypatch.setenv("ORIA_PLUGIN_SUPABASE_CLIENT_SECRET", "supabase-secret")
    monkeypatch.setenv(
        "ORIA_PLUGIN_SUPABASE_REDIRECT_URI",
        "https://api.example.com/plugins/oauth/supabase/callback",
    )
    monkeypatch.setattr(
        plugins,
        "_oauth_state_insert",
        lambda **kwargs: saved.update(kwargs),
    )

    url = plugins.create_oauth_authorization_url(
        user_id="user-1",
        provider="supabase",
    )
    query = parse_qs(urlparse(url).query)

    assert url.startswith("https://api.supabase.com/v1/oauth/authorize?")
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == [saved["state"]]
    assert "scope" not in query


def test_frontend_redirect_requires_https(monkeypatch):
    monkeypatch.setenv("ORIA_PLUGINS_FRONTEND_URL", "http://myoriaai.com")

    with pytest.raises(plugins.PluginConfigurationError):
        plugins.frontend_plugins_url(status="connected")
