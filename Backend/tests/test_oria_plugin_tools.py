import os

os.environ.setdefault("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault(
    "SUPABASE_SERVICE_ROLE_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJzZXJ2aWNlX3JvbGUiLCJyb2xlIjoic2VydmljZV9yb2xlIn0.signature",
)

from app.services import oria_plugins_service as plugins
from app.services.oria_plugin_tools import (
    OriaPluginToolExecutor,
    plugin_tools_requested,
)


def test_plugin_tools_require_explicit_service_intent():
    assert plugin_tools_requested("Consulte mes e-mails Gmail reçus hier.")
    assert plugin_tools_requested("Liste mes dépôts GitHub publics.")
    assert plugin_tools_requested("Affiche mes projets Supabase.")
    assert plugin_tools_requested("Vérifie mes services Render.")
    assert not plugin_tools_requested("Explique-moi les bases de données relationnelles.")


def test_tool_list_is_limited_to_explicitly_requested_connected_provider(monkeypatch):
    monkeypatch.setattr(
        plugins,
        "list_connections",
        lambda user_id: [
            {"provider": "google", "status": "connected"},
            {"provider": "github", "status": "connected"},
            {"provider": "render", "status": "reauth_required"},
        ],
    )
    executor = OriaPluginToolExecutor("user-1")

    tools = executor.tools_for_message("Recherche dans Gmail les factures récentes.")

    assert [tool["name"] for tool in tools] == [
        "gmail_search_messages",
        "gmail_read_message",
    ]
    assert all(tool["strict"] is True for tool in tools)
    assert all(tool["parameters"]["additionalProperties"] is False for tool in tools)


def test_unconnected_provider_has_no_chat_tools(monkeypatch):
    monkeypatch.setattr(plugins, "list_connections", lambda user_id: [])
    executor = OriaPluginToolExecutor("user-1")

    assert executor.tools_for_message("Liste mes projets Supabase.") == []


def test_github_tool_returns_only_public_allowlisted_repository_fields(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(
        executor,
        "_connection_credentials",
        lambda provider: {"access_token": "test-token"},
    )
    monkeypatch.setattr(executor, "_audit_start", lambda provider, name: "audit-1")
    finished = {}
    monkeypatch.setattr(
        executor,
        "_audit_finish",
        lambda audit_id, **kwargs: finished.update(kwargs),
    )
    monkeypatch.setattr(
        plugins,
        "_http_json",
        lambda method, url, **kwargs: [
            {
                "full_name": "demo/public",
                "private": False,
                "description": "Public project",
                "html_url": "https://github.com/demo/public",
                "language": "Python",
                "stargazers_count": 4,
                "updated_at": "2026-01-01T00:00:00Z",
                "permissions": {"admin": True},
            },
            {"full_name": "demo/private", "private": True},
        ],
    )

    result = executor.execute(
        "github_list_public_repositories",
        {"username": "demo"},
    )

    assert result["success"] is True
    assert result["count"] == 1
    assert result["repositories"][0]["name"] == "demo/public"
    assert "permissions" not in result["repositories"][0]
    assert finished["status"] == "success"


def test_gmail_message_id_is_validated_before_provider_request(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(
        executor,
        "_connection_credentials",
        lambda provider: {"access_token": "test-token"},
    )
    monkeypatch.setattr(executor, "_audit_start", lambda provider, name: "audit-1")
    monkeypatch.setattr(executor, "_audit_finish", lambda audit_id, **kwargs: None)
    called = {"value": False}

    def fake_http(*args, **kwargs):
        called["value"] = True
        return {}

    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor.execute(
        "gmail_read_message",
        {"message_id": "bad/id"},
    )

    assert result["success"] is False
    assert called["value"] is False


def test_unknown_tool_is_rejected():
    executor = OriaPluginToolExecutor("user-1")
    try:
        executor.execute("supabase_run_sql", {})
    except ValueError as exc:
        assert "non autorisé" in str(exc)
    else:
        raise AssertionError("Un outil hors allowlist a été accepté.")
