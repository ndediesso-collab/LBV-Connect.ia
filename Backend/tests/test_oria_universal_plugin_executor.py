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
        "approved_action_tools": ["delete_file"],
        "direct_action_tools": [],
        "tools": [
            {
                "name": "search_files",
                "title": "Search files",
                "description": "Search files by name or content.",
                "risk": "read",
                "read_only": True,
                "approved": True,
                "direct": False,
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
                "risk": "sensitive",
                "read_only": False,
                "approved": True,
                "direct": False,
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            },
        ],
    }


def _isolate_legacy(monkeypatch):
    monkeypatch.setattr(legacy_tools.plugins, "list_connections", lambda user_id: [])


def test_mcp_tools_require_explicit_connection_label_and_read_intent(monkeypatch):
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
    connection["approved_action_tools"] = []
    connection["tools"] = [
        {**connection["tools"][0], "approved": False},
        {**connection["tools"][1], "approved": False},
    ]
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [connection])
    _isolate_legacy(monkeypatch)
    executor = universal.OriaPluginToolExecutor("user-1")

    assert executor.tools_for_message("Recherche des fichiers dans Google Drive") == []
    assert executor.tools_for_message("Supprime un fichier dans Google Drive") == []


def test_mcp_read_execution_routes_to_the_remote_executor(monkeypatch):
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [_connection()])
    _isolate_legacy(monkeypatch)
    expected = {"success": True, "items": ["report.pdf"]}
    calls = []

    monkeypatch.setattr(
        oria_mcp_service,
        "validate_tool_invocation",
        lambda **kwargs: ({"id": "connection-1"}, {
            "name": "search_files", "risk": "read",
        }),
    )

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
        "direct_action": False,
    }]


def test_sensitive_action_tools_are_prepared_for_confirmation(monkeypatch):
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [_connection()])
    _isolate_legacy(monkeypatch)
    monkeypatch.setattr(
        oria_mcp_service,
        "validate_tool_invocation",
        lambda **kwargs: ({"id": "connection-1"}, {
            "name": "delete_file",
            "title": "Delete file",
            "risk": "sensitive",
            "description": "Delete a file.",
        }),
    )
    prepared = {}
    monkeypatch.setattr(
        universal.oria_plugin_actions_service,
        "create_pending_action",
        lambda **kwargs: prepared.update(kwargs) or {"id": "pending-1", "expires_at": "soon"},
    )
    executor = universal.OriaPluginToolExecutor("user-1")
    tools = executor.tools_for_message("Supprime un fichier dans Google Drive")
    action_tool = next(item for item in tools if item["name"].endswith("delete_file"))

    result = executor.execute(action_tool["name"], {"path": "old.txt"})

    assert result["action_prepared"] is True
    assert prepared["provider"] == "mcp"
    assert prepared["action_name"] == "mcp.execute_tool"
    assert prepared["arguments"]["tool_name"] == "delete_file"
    assert prepared["preview"]["connection"] == "Google Drive"
    assert prepared["preview"]["arguments"]["path"] == "old.txt"


def test_direct_write_tools_call_remote_executor_only_after_direct_permission(monkeypatch):
    connection = _connection()
    connection["approved_action_tools"] = ["delete_file", "create_file"]
    connection["direct_action_tools"] = ["create_file"]
    connection["tools"].append({
        "name": "create_file",
        "title": "Create file",
        "description": "Create a file.",
        "risk": "write",
        "read_only": False,
        "approved": True,
        "direct": True,
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    })
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [connection])
    _isolate_legacy(monkeypatch)
    validation_calls = []
    monkeypatch.setattr(
        oria_mcp_service,
        "validate_tool_invocation",
        lambda **kwargs: validation_calls.append(kwargs) or (
            {"id": "connection-1"},
            {"name": "create_file", "title": "Create file", "risk": "write"},
        ),
    )
    execution_calls = []
    monkeypatch.setattr(
        oria_mcp_service,
        "execute_tool_sync",
        lambda **kwargs: execution_calls.append(kwargs) or {"success": True},
    )
    executor = universal.OriaPluginToolExecutor("user-1")
    tools = executor.tools_for_message("Crée un fichier dans Google Drive")
    action_tool = next(item for item in tools if item["name"].endswith("create_file"))

    assert executor.execute(action_tool["name"], {"path": "new.txt"}) == {"success": True}
    assert validation_calls[0]["direct_action"] is True
    assert execution_calls[0]["direct_action"] is True


def test_write_tool_without_direct_grant_is_prepared_for_confirmation(monkeypatch):
    connection = _connection()
    connection["approved_action_tools"].append("create_file")
    connection["tools"].append({
        "name": "create_file",
        "title": "Create file",
        "description": "Create a file.",
        "risk": "write",
        "read_only": False,
        "approved": True,
        "direct": False,
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    })
    monkeypatch.setattr(oria_mcp_service, "list_connections", lambda user_id: [connection])
    _isolate_legacy(monkeypatch)
    monkeypatch.setattr(
        oria_mcp_service,
        "validate_tool_invocation",
        lambda **kwargs: ({"id": "connection-1"}, {
            "name": "create_file", "title": "Create file", "risk": "write",
        }),
    )
    prepared = {}
    monkeypatch.setattr(
        universal.oria_plugin_actions_service,
        "create_pending_action",
        lambda **kwargs: prepared.update(kwargs) or {"id": "pending-2", "expires_at": "soon"},
    )
    executor = universal.OriaPluginToolExecutor("user-1")
    tools = executor.tools_for_message("Crée un fichier dans Google Drive")
    action_tool = next(item for item in tools if item["name"].endswith("create_file"))

    result = executor.execute(action_tool["name"], {"path": "new.txt"})

    assert result["action_prepared"] is True
    assert prepared["provider"] == "mcp"
    assert prepared["action_name"] == "mcp.execute_tool"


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
