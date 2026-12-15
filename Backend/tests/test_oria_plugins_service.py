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


def test_google_oauth_requests_read_only_workspace_scopes_and_pkce(monkeypatch):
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

    scopes = set(query["scope"][0].split())
    assert scopes == {
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/documents.readonly",
        "https://www.googleapis.com/auth/spreadsheets.readonly",
        "https://www.googleapis.com/auth/presentations.readonly",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events.freebusy",
        "https://www.googleapis.com/auth/calendar.events.readonly",
        "https://www.googleapis.com/auth/userinfo.profile",
        "https://www.googleapis.com/auth/chat.spaces.readonly",
        "https://www.googleapis.com/auth/chat.memberships.readonly",
        "https://www.googleapis.com/auth/chat.messages.readonly",
        "https://www.googleapis.com/auth/tasks.readonly",
        "https://www.googleapis.com/auth/contacts.readonly",
    }
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == [saved["state"]]
    assert not any(scope.endswith((".send", ".modify", ".compose")) for scope in scopes)
    assert "https://www.googleapis.com/auth/drive" not in scopes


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


def test_oauth_callback_returns_to_unified_mcp_manager(monkeypatch):
    monkeypatch.setenv("ORIA_PLUGINS_FRONTEND_URL", "https://myoriaai.com")
    url = plugins.frontend_plugins_url(status="connected", provider="google")
    assert url == "https://myoriaai.com/settings/plugins/mcp?status=connected&provider=google"


def test_supabase_platform_token_exchange_uses_basic_auth_and_pkce(monkeypatch):
    monkeypatch.setenv("ORIA_PLUGIN_SUPABASE_CLIENT_ID", "supabase-client")
    monkeypatch.setenv("ORIA_PLUGIN_SUPABASE_CLIENT_SECRET", "supabase-secret")
    monkeypatch.setenv(
        "ORIA_PLUGIN_SUPABASE_REDIRECT_URI",
        "https://api.example.com/plugins/oauth/supabase/callback",
    )
    captured = {}

    def fake_http_json(method, url, *, headers=None, data=None, params=None):
        captured.update({
            "method": method,
            "url": url,
            "headers": headers or {},
            "data": data or {},
        })
        return {
            "access_token": "platform-access-token",
            "refresh_token": "platform-refresh-token",
            "expires_in": 3600,
            "token_type": "Bearer",
        }

    monkeypatch.setattr(plugins, "_http_json", fake_http_json)

    token = plugins._post_oauth_token(
        "supabase",
        grant_type="authorization_code",
        code="one-time-auth-code",
        verifier="pkce-code-verifier",
    )

    expected_basic = base64.b64encode(
        b"supabase-client:supabase-secret"
    ).decode("ascii")
    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.supabase.com/v1/oauth/token"
    assert captured["headers"]["Authorization"] == f"Basic {expected_basic}"
    assert captured["data"] == {
        "grant_type": "authorization_code",
        "code": "one-time-auth-code",
        "redirect_uri": "https://api.example.com/plugins/oauth/supabase/callback",
        "code_verifier": "pkce-code-verifier",
    }
    assert token["access_token"] == "platform-access-token"


def test_supabase_oauth_callback_persists_connection_after_identity_check(monkeypatch):
    calls = {}
    token_response = {
        "access_token": "platform-access-token",
        "refresh_token": "platform-refresh-token",
        "expires_in": 3600,
        "token_type": "Bearer",
    }

    monkeypatch.setattr(
        plugins,
        "_consume_oauth_state",
        lambda **kwargs: ("user-123", {"code_verifier": "stored-pkce-verifier"}),
    )

    def fake_exchange(provider, *, grant_type, code=None, verifier=None, refresh_token=None):
        calls["exchange"] = {
            "provider": provider,
            "grant_type": grant_type,
            "code": code,
            "verifier": verifier,
        }
        return token_response

    monkeypatch.setattr(plugins, "_post_oauth_token", fake_exchange)
    monkeypatch.setattr(
        plugins,
        "_provider_identity",
        lambda provider, access_token: (
            "supabase-platform",
            "Compte Supabase",
            [],
            {"project_count": 2},
        ),
    )
    monkeypatch.setattr(plugins, "_connection_row", lambda user_id, provider: None)

    def fake_save(**kwargs):
        calls["save"] = kwargs

    monkeypatch.setattr(plugins, "_save_connection", fake_save)

    user_id = plugins.complete_oauth_callback(
        provider="supabase",
        code="one-time-auth-code",
        state="signed-state-value",
    )

    assert user_id == "user-123"
    assert calls["exchange"] == {
        "provider": "supabase",
        "grant_type": "authorization_code",
        "code": "one-time-auth-code",
        "verifier": "stored-pkce-verifier",
    }
    assert calls["save"]["user_id"] == "user-123"
    assert calls["save"]["provider"] == "supabase"
    assert calls["save"]["provider_account_id"] == "supabase-platform"
    assert calls["save"]["credentials"]["access_token"] == "platform-access-token"
    assert calls["save"]["credentials"]["refresh_token"] == "platform-refresh-token"
    assert calls["save"]["metadata"] == {"project_count": 2}


def test_connection_row_treats_none_maybe_single_response_as_missing(monkeypatch):
    class Query:
        def select(self, *_args, **_kwargs):
            return self

        def eq(self, *_args, **_kwargs):
            return self

        def maybe_single(self):
            return self

        def execute(self):
            # Reproduces the exact PostgREST client behavior shown in Render logs.
            return None

    class FakeSupabase:
        def table(self, table_name):
            assert table_name == "oria_plugin_connections"
            return Query()

    monkeypatch.setattr(plugins, "supabase", FakeSupabase())

    assert plugins._connection_row("user-123", "github") is None


def test_connection_row_treats_empty_api_response_as_missing(monkeypatch):
    class EmptyResponse:
        data = None

    class Query:
        def select(self, *_args, **_kwargs):
            return self

        def eq(self, *_args, **_kwargs):
            return self

        def maybe_single(self):
            return self

        def execute(self):
            return EmptyResponse()

    class FakeSupabase:
        def table(self, table_name):
            assert table_name == "oria_plugin_connections"
            return Query()

    monkeypatch.setattr(plugins, "supabase", FakeSupabase())

    assert plugins._connection_row("user-123", "github") is None



def test_gmail_send_scope_upgrade_is_incremental_and_bound_to_existing_connection(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(service, "_provider_config", lambda provider: {
        "client_id": "client-id", "client_secret": "client-secret",
        "redirect_uri": "https://api.example.com/plugins/oauth/google/callback",
    })
    inserted = {}
    monkeypatch.setattr(
        service, "_oauth_state_insert",
        lambda **kwargs: inserted.update(kwargs),
    )
    monkeypatch.setattr(
        service, "_connection_row",
        lambda user_id, provider: {"status": "connected", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]},
    )

    url = service.create_oauth_authorization_url(
        user_id="user-1", provider="google", purpose="gmail_send_scope_upgrade",
    )
    params = parse_qs(urlparse(url).query)

    assert "https://www.googleapis.com/auth/gmail.send" in params["scope"][0]
    assert params["include_granted_scopes"] == ["true"]
    assert inserted["purpose"] == "gmail_send_scope_upgrade"


def test_gmail_send_scope_upgrade_requires_existing_google_connection(monkeypatch):
    import pytest
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(service, "_provider_config", lambda provider: {
        "client_id": "client-id", "client_secret": "client-secret",
        "redirect_uri": "https://api.example.com/callback",
    })
    monkeypatch.setattr(service, "_connection_row", lambda user_id, provider: None)

    with pytest.raises(service.PluginCredentialError, match="Connecte d'abord Gmail"):
        service.create_oauth_authorization_url(
            user_id="user-1", provider="google", purpose="gmail_send_scope_upgrade",
        )


def test_google_callback_persists_effective_incremental_scopes(monkeypatch):
    from app.services import oria_plugins_service as service

    previous = {
        "id": "conn-1", "user_id": "user-1", "provider": "google",
        "credential_ciphertext": service._encrypt_json(
            {"refresh_token": "old-refresh"},
            aad=service._connection_aad("user-1", "google", "conn-1"),
        ),
        "status": "connected",
    }
    monkeypatch.setattr(service, "_consume_oauth_state", lambda **kwargs: (
        "user-1", {"purpose": "gmail_send_scope_upgrade", "code_verifier": "verifier"},
    ))
    monkeypatch.setattr(service, "_post_oauth_token", lambda *args, **kwargs: {
        "access_token": "new-access", "refresh_token": "new-refresh",
        "expires_in": 3600,
        "scope": "openid email profile https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send",
    })
    monkeypatch.setattr(service, "_provider_identity", lambda provider, token: (
        "google-user", "user@example.com",
        ["openid", "email", "profile", "https://www.googleapis.com/auth/gmail.readonly"],
        {"email": "user@example.com"},
    ))
    monkeypatch.setattr(service, "_connection_row", lambda user_id, provider: previous)
    saved = {}
    monkeypatch.setattr(service, "_save_connection", lambda **kwargs: saved.update(kwargs))

    service.complete_oauth_callback(provider="google", code="oauth-code", state="oauth-state")

    assert "https://www.googleapis.com/auth/gmail.send" in saved["scopes"]
    assert saved["credentials"]["refresh_token"] == "new-refresh"


def test_google_callback_rejects_send_upgrade_when_user_did_not_grant_scope(monkeypatch):
    import pytest
    from app.services import oria_plugins_service as service

    previous = {
        "id": "conn-1", "user_id": "user-1", "provider": "google",
        "credential_ciphertext": service._encrypt_json(
            {"refresh_token": "old-refresh"},
            aad=service._connection_aad("user-1", "google", "conn-1"),
        ),
        "status": "connected",
    }
    monkeypatch.setattr(service, "_consume_oauth_state", lambda **kwargs: (
        "user-1", {"purpose": "gmail_send_scope_upgrade", "code_verifier": "verifier"},
    ))
    monkeypatch.setattr(service, "_post_oauth_token", lambda *args, **kwargs: {
        "access_token": "new-access", "refresh_token": "new-refresh",
        "expires_in": 3600,
        "scope": "openid email profile https://www.googleapis.com/auth/gmail.readonly",
    })
    monkeypatch.setattr(service, "_provider_identity", lambda provider, token: (
        "google-user", "user@example.com",
        ["openid", "email", "profile", "https://www.googleapis.com/auth/gmail.readonly"],
        {"email": "user@example.com"},
    ))
    monkeypatch.setattr(service, "_connection_row", lambda user_id, provider: previous)
    monkeypatch.setattr(service, "_save_connection", lambda **kwargs: pytest.fail("must not save downgraded scopes"))

    with pytest.raises(service.PluginCredentialError, match="n'a pas été accordée"):
        service.complete_oauth_callback(provider="google", code="oauth-code", state="oauth-state")


def test_github_write_scope_upgrade_requests_public_repo_not_private_repo(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(
        service, "_provider_config",
        lambda provider: {
            "client_id": "client-id",
            "client_secret": "client-secret",
            "redirect_uri": "https://api.example.com/plugins/oauth/github/callback",
        },
    )
    captured = {}
    monkeypatch.setattr(
        service, "_oauth_state_insert",
        lambda **kwargs: captured.update(kwargs),
    )
    monkeypatch.setattr(
        service, "_connection_row",
        lambda user_id, provider: {"status": "connected", "scopes": ["read:user", "user:email"]},
    )

    url = service.create_oauth_authorization_url(
        user_id="user-1",
        provider="github",
        purpose="github_public_repo_write_upgrade",
    )
    scopes = parse_qs(urlparse(url).query)["scope"][0].split()

    assert "public_repo" in scopes
    assert "repo" not in scopes
    assert captured["purpose"] == "github_public_repo_write_upgrade"


def test_supabase_database_write_upgrade_requires_existing_connection_and_uses_pkce(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(
        service, "_provider_config",
        lambda provider: {
            "client_id": "client-id",
            "client_secret": "client-secret",
            "redirect_uri": "https://api.example.com/plugins/oauth/supabase/callback",
        },
    )
    captured = {}
    monkeypatch.setattr(
        service, "_oauth_state_insert",
        lambda **kwargs: captured.update(kwargs),
    )
    monkeypatch.setattr(
        service, "_connection_row",
        lambda user_id, provider: {"status": "connected", "scopes": ["database:read"]},
    )

    url = service.create_oauth_authorization_url(
        user_id="user-1",
        provider="supabase",
        purpose="supabase_database_write_upgrade",
    )
    params = parse_qs(urlparse(url).query)

    assert url.startswith("https://api.supabase.com/v1/oauth/authorize?")
    assert params["code_challenge_method"] == ["S256"]
    assert captured["purpose"] == "supabase_database_write_upgrade"


def test_supabase_callback_records_explicit_database_write_opt_in_without_scope_field(monkeypatch):
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(
        service, "_consume_oauth_state",
        lambda **kwargs: ("user-1", {
            "purpose": "supabase_database_write_upgrade",
            "code_verifier": "verifier",
        }),
    )
    monkeypatch.setattr(
        service, "_connection_row",
        lambda user_id, provider: {
            "id": "connection-1", "user_id": user_id, "provider": provider,
            "status": "connected", "scopes": ["database:read"],
            "credential_ciphertext": "ciphertext",
        },
    )
    monkeypatch.setattr(service, "_decrypt_json", lambda *args, **kwargs: {"refresh_token": "refresh"})
    monkeypatch.setattr(
        service, "_post_oauth_token",
        lambda *args, **kwargs: {"access_token": "access", "expires_in": 3600},
    )
    monkeypatch.setattr(
        service, "_provider_identity",
        lambda *args, **kwargs: (
            "supabase-platform", "Compte Supabase", [],
            {"project_count": 1, "project_refs": ["abcdefghijklmnopqrst"]},
        ),
    )
    saved = {}
    monkeypatch.setattr(service, "_save_connection", lambda **kwargs: saved.update(kwargs))

    result = service.complete_oauth_callback(
        provider="supabase", code="oauth-code", state="oauth-state"
    )

    assert result == "user-1"
    assert "database:write" in saved["scopes"]
    assert saved["metadata"]["project_refs"] == ["abcdefghijklmnopqrst"]
    assert saved["metadata"]["project_access"] == "selected"


def test_github_callback_persists_incremental_public_repo_scope(monkeypatch):
    from app.services import oria_plugins_service as service

    monkeypatch.setattr(
        service, "_consume_oauth_state",
        lambda **kwargs: ("user-1", {
            "purpose": "github_public_repo_write_upgrade",
        }),
    )
    monkeypatch.setattr(
        service, "_connection_row",
        lambda user_id, provider: {
            "id": "connection-1", "user_id": user_id, "provider": provider,
            "status": "connected", "scopes": ["read:user", "user:email"],
            "credential_ciphertext": "ciphertext",
        },
    )
    monkeypatch.setattr(service, "_decrypt_json", lambda *args, **kwargs: {"access_token": "old"})
    monkeypatch.setattr(
        service, "_post_oauth_token",
        lambda *args, **kwargs: {
            "access_token": "new",
            "scope": "read:user, user:email, public_repo",
        },
    )
    monkeypatch.setattr(
        service, "_provider_identity",
        lambda *args, **kwargs: (
            "123", "github-user", ["read:user", "user:email"], {"login": "github-user"}
        ),
    )
    saved = {}
    monkeypatch.setattr(service, "_save_connection", lambda **kwargs: saved.update(kwargs))

    service.complete_oauth_callback(
        provider="github", code="oauth-code", state="oauth-state"
    )

    assert "public_repo" in saved["scopes"]
    assert "repo" not in saved["scopes"]
