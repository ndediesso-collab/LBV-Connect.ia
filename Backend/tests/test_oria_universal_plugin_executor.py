from __future__ import annotations

from app.services import oria_mcp_service
from app.services import oria_universal_plugin_executor as universal
from app.services import oria_plugin_tools as legacy_tools


def _connection():
    return {
        "id": "connection-1",
        "name": "Google Drive",
        "slug": "google-drive",
        "status": "connected",
        "approved_tools": ["search_files"],
        "tools": [
            {
                "name": "search_files",
                "title": "Search files",
                "description": "Search files by name or content.",
                "read_only": True,
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "delete_file",
                "title": "Delete file",
                "description": "Delete a file.",
                "read_only": False,
                "input_schema": {"type": "object", "properties": {}},
            },
        ],
    }


def _isolate_legacy(monkeypatch):
    monkeypatch.setattr(legacy_tools.plugins, "list_connections", lambda user_id: [])


def test_mcp_tools_require_read_intent_explicit_connection_and_approval(monkeypatch):
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [_connection()])
    _isolate_legacy(monkeypatch)
    executor = universal.OriaPluginToolExecutor("user-1")

    definitions = executor.tools_for_message("Recherche des fichiers dans Google Drive")

    assert [item["name"] for item in definitions] == ["mcp_google_drive_search_files"]
    assert definitions[0]["parameters"]["additionalProperties"] is False
    assert universal.plugin_tools_requested("Recherche des fichiers dans Google Drive", user_id="user-1")
    assert not universal.plugin_tools_requested("Explique-moi Google Drive", user_id="user-1")
    assert not universal._mcp_connections_requested("Recherche des fichiers dans Drive", user_id=None)


def test_unapproved_mcp_tools_are_not_published(monkeypatch):
    connection = _connection()
    connection["approved_tools"] = []
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [connection])
    _isolate_legacy(monkeypatch)
    executor = universal.OriaPluginToolExecutor("user-1")
    assert executor.tools_for_message("Recherche des fichiers dans Google Drive") == []


def test_mcp_execution_routes_to_the_remote_executor(monkeypatch):
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [_connection()])
    _isolate_legacy(monkeypatch)
    expected = {"success": True, "items": ["report.pdf"]}
    calls = []

    def fake_execute(**kwargs):
        calls.append(kwargs)
        return expected

    monkeypatch.setattr(oria_mcp_service, "execute_tool_sync", fake_execute)
    executor = universal.OriaPluginToolExecutor("user-1")
    tools = executor.tools_for_message("Liste les fichiers de Google Drive")
    result = executor.execute(tools[0]["name"], {"query": "report"})

    assert result == expected
    assert calls == [{
        "user_id": "user-1",
        "connection_id": "connection-1",
        "tool_name": "search_files",
        "arguments": {"query": "report"},
    }]


def test_existing_static_plugin_intents_are_preserved():
    assert universal.plugin_tools_requested("Consulte mes e-mails Gmail reçus hier.")


def test_custom_connection_labels_work_without_hard_coded_provider_names(monkeypatch):
    custom = _connection()
    custom["name"] = "Mon CRM"
    custom["slug"] = "mon-crm"
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [custom])
    _isolate_legacy(monkeypatch)
    executor = universal.OriaPluginToolExecutor("user-1")

    tools = executor.tools_for_message("Recherche les fiches clients dans Mon CRM")

    assert [item["name"] for item in tools] == ["mcp_mon_crm_search_files"]
