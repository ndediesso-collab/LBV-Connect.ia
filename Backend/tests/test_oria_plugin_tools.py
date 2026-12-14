import base64
import os

import pytest

os.environ.setdefault("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("OPENAI_KEY", "sk-test-only")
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
        "gmail_read_thread",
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


def _usage(input_tokens, output_tokens):
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }


class _FakeResponses:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


class _FakeExecutor:
    MAX_CALLS_PER_TURN = 20

    def __init__(self):
        self.calls = []

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return {"success": True, "count": 2, "items": ["A", "B"]}


def _function_call_response(name="gmail_search_messages", arguments=None):
    return {
        "id": "resp-with-tool",
        "output": [{
            "type": "function_call",
            "call_id": "call-1",
            "name": name,
            "arguments": arguments or '{"query":"invoice","max_results":2}',
        }],
        "usage": _usage(10, 4),
    }


def test_openai_tool_loop_accumulates_usage_and_executes_only_per_turn_allowlist(monkeypatch):
    from types import SimpleNamespace
    from app.services.openai_service import OpenAIService

    final_response = {
        "id": "resp-final",
        "output": [{"type": "message"}],
        "output_text": "J'ai trouvé deux messages.",
        "usage": _usage(20, 6),
    }
    responses = _FakeResponses([final_response])
    service = OpenAIService(
        client=SimpleNamespace(responses=responses),
        async_client=object(),
    )
    executor = _FakeExecutor()
    original = _function_call_response()

    result, usage, web_calls, usage_parts = service._complete_plugin_tool_calls(
        response=original,
        request={"model": "gpt-test", "tools": [{"type": "function"}]},
        executor=executor,
        allowed_tool_names={"gmail_search_messages"},
        web=False,
    )

    assert result is final_response
    assert executor.calls == [
        ("gmail_search_messages", {"query": "invoice", "max_results": 2})
    ]
    assert usage["input_tokens"] == 30
    assert usage["output_tokens"] == 10
    assert usage["total_tokens"] == 40
    assert web_calls == 0
    assert [part["request_id"] for part in usage_parts] == ["resp-with-tool", "resp-final"]
    assert [part["usage"]["total_tokens"] for part in usage_parts] == [14, 26]
    assert responses.requests[0]["previous_response_id"] == "resp-with-tool"
    assert responses.requests[0]["input"][0]["type"] == "function_call_output"


def test_openai_tool_loop_refuses_a_tool_not_enabled_for_the_requested_provider():
    from types import SimpleNamespace
    from app.services.openai_service import OpenAIService

    final_response = {
        "id": "resp-final",
        "output": [{"type": "message"}],
        "output_text": "Aucun outil disponible pour cette action.",
        "usage": _usage(2, 2),
    }
    responses = _FakeResponses([final_response])
    service = OpenAIService(
        client=SimpleNamespace(responses=responses),
        async_client=object(),
    )
    executor = _FakeExecutor()

    service._complete_plugin_tool_calls(
        response=_function_call_response(name="render_list_services", arguments="{}"),
        request={"model": "gpt-test", "tools": [{"type": "function"}]},
        executor=executor,
        allowed_tool_names={"gmail_search_messages"},
        web=False,
    )

    assert executor.calls == []
    output = responses.requests[0]["input"][0]["output"]
    assert "pas autorisé" in output


def test_plugin_request_detector_requires_a_read_action_and_matches_only_supported_render_reads():
    assert plugin_tools_requested("Comment fonctionne Gmail ?") is False
    assert plugin_tools_requested("Consulte mes mails Gmail.") is True
    assert plugin_tools_requested("Liste mes services Render.") is True
    assert plugin_tools_requested("Vérifie mes déploiements sur Render.") is True
    # Natural short commands used in the main ORIA chat must activate the tool path.
    assert plugin_tools_requested("Essaies Supabase.") is True
    assert plugin_tools_requested("Teste Supabase.") is True
    assert plugin_tools_requested("Ouvre Git.") is True
    assert plugin_tools_requested("Essaie GitHub.") is True
    assert plugin_tools_requested("Parle-moi de Git.") is False


def test_github_read_repository_file_redacts_known_secrets(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    source = 'API_KEY = "sk-proj-abcdefghijklmnopqrstuvwxyz0123456789"\\nprint("hello")'
    encoded = base64.b64encode(source.encode("utf-8")).decode("ascii")
    responses = iter([
        {"private": False, "default_branch": "main"},
        {"type": "file", "size": len(source), "encoding": "base64", "content": encoded, "path": "src/main.py"},
    ])
    monkeypatch.setattr(plugins, "_http_json", lambda *args, **kwargs: next(responses))

    result = executor._github_read_repository_file(
        "test-token",
        {"repository": "demo/public", "path": "src/main.py", "ref": None},
    )

    assert result["success"] is True
    assert "[REDACTED]" in result["content"]
    assert "sk-proj-abcdefghijklmnopqrstuvwxyz" not in result["content"]
    assert 'print("hello")' in result["content"]


def test_github_read_repository_file_blocks_sensitive_paths_before_network(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    called = {"value": False}
    def fake_http(*args, **kwargs):
        called["value"] = True
        return {}
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    with pytest.raises(ValueError, match="fichier sensible"):
        executor._github_read_repository_file(
            "test-token",
            {"repository": "demo/public", "path": ".env.production", "ref": None},
        )
    assert called["value"] is False


def test_github_repository_tree_filters_secret_files(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    responses = iter([
        {"private": False, "default_branch": "main"},
        {"truncated": False, "tree": [
            {"path": "src/main.py", "type": "blob", "size": 123},
            {"path": ".env", "type": "blob", "size": 50},
            {"path": "docs", "type": "tree"},
        ]},
    ])
    monkeypatch.setattr(plugins, "_http_json", lambda *args, **kwargs: next(responses))

    result = executor._github_list_repository_files(
        "test-token",
        {"repository": "demo/public", "ref": None, "path": None},
    )
    assert result["success"] is True
    assert [item["path"] for item in result["files"]] == ["src/main.py", "docs"]


def test_supabase_list_tables_uses_read_only_management_endpoint(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    captured = {}
    def fake_http(method, url, **kwargs):
        captured.update({"method": method, "url": url, **kwargs})
        return [{"table_schema": "public", "table_name": "customers", "table_type": "BASE TABLE"}]
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._supabase_list_tables(
        "test-token",
        {"project_ref": "abcdefghijklmnopqrst", "schema": "public"},
    )

    assert result["success"] is True
    assert result["tables"] == [{"schema": "public", "name": "customers", "type": "BASE TABLE"}]
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/database/query/read-only")
    assert "information_schema.tables" in captured["json"]["query"]
    assert "LIMIT 100" in captured["json"]["query"]


def test_supabase_read_only_query_rejects_mutations_before_network(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    called = {"value": False}
    def fake_http(*args, **kwargs):
        called["value"] = True
        return []
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    with pytest.raises(ValueError, match="SELECT et WITH"):
        executor._supabase_readonly_query(
            "test-token", "abcdefghijklmnopqrst", "DELETE FROM public.customers"
        )
    assert called["value"] is False


def test_supabase_inspect_table_returns_columns_constraints_and_rls_policies(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    def fake_http(method, url, **kwargs):
        query = kwargs["json"]["query"]
        if "information_schema.columns" in query:
            return [{"column_name": "id", "data_type": "uuid", "is_nullable": "NO"}]
        if "pg_catalog.pg_constraint" in query:
            return [{"name": "customers_pkey", "type": "p", "definition": "PRIMARY KEY (id)"}]
        if "pg_catalog.pg_policies" in query:
            return [{"policyname": "owner_select", "cmd": "SELECT", "using_expression": "(auth.uid() = owner_id)"}]
        if "relrowsecurity" in query:
            return [{"rls_enabled": True, "force_rls": False}]
        return []
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._supabase_inspect_table(
        "test-token",
        {"project_ref": "abcdefghijklmnopqrst", "schema": "public", "table_name": "customers"},
    )

    assert result["success"] is True
    assert result["exists"] is True
    assert result["rls"]["rls_enabled"] is True
    assert result["columns"][0]["column_name"] == "id"
    assert result["constraints"][0]["name"] == "customers_pkey"
    assert result["policies"][0]["policyname"] == "owner_select"


def test_gmail_read_thread_returns_all_message_bodies_in_order(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(executor, "_connection_credentials", lambda provider: {"access_token": "test-token"})
    monkeypatch.setattr(executor, "_audit_start", lambda provider, name: "audit-1")
    monkeypatch.setattr(executor, "_audit_finish", lambda audit_id, **kwargs: None)
    responses = iter([
        {
            "id": "thread-1",
            "historyId": "history-1",
            "messages": [
                {
                    "id": "message-1", "internalDate": "1760000000000", "snippet": "First message",
                    "payload": {
                        "mimeType": "text/plain",
                        "headers": [{"name": "Subject", "value": "Question"}],
                        "body": {"data": base64.urlsafe_b64encode(b"First body").decode("ascii").rstrip("=")},
                    },
                },
                {
                    "id": "message-2", "internalDate": "1760000001000", "snippet": "Second message",
                    "payload": {
                        "mimeType": "text/plain",
                        "headers": [{"name": "From", "value": "reply@example.com"}],
                        "body": {"data": base64.urlsafe_b64encode(b"Second body").decode("ascii").rstrip("=")},
                    },
                },
            ],
        }
    ])
    monkeypatch.setattr(plugins, "_http_json", lambda *args, **kwargs: next(responses))

    result = executor.execute("gmail_read_thread", {"thread_id": "thread-1"})

    assert result["success"] is True
    assert result["message_count"] == 2
    assert [message["body_text"] for message in result["messages"]] == ["First body", "Second body"]
    assert result["messages"][0]["headers"]["subject"] == "Question"


def test_gmail_read_thread_rejects_invalid_thread_id_before_provider_request(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(executor, "_audit_start", lambda provider, name: "audit-1")
    monkeypatch.setattr(executor, "_audit_finish", lambda audit_id, **kwargs: None)
    called = {"value": False}
    def fake_http(*args, **kwargs):
        called["value"] = True
        return {}
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor.execute("gmail_read_thread", {"thread_id": "bad/id"})

    assert result["success"] is False
    assert called["value"] is False


def test_render_deploys_returns_safe_deployment_metadata(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    captured = {}
    def fake_http(method, url, **kwargs):
        captured.update({"method": method, "url": url, **kwargs})
        return [{
            "deploy": {
                "id": "dep-123456",
                "status": "live",
                "trigger": "commit",
                "commit": {"id": "abc123", "message": "Fix server startup"},
                "startedAt": "2026-12-05T10:00:00Z",
                "finishedAt": "2026-12-05T10:02:00Z",
            }
        }]
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._render_deploys(
        "test-token", {"service_id": "srv-123456", "limit": 10}
    )

    assert result["success"] is True
    assert result["deploys"][0]["status"] == "live"
    assert result["deploys"][0]["commit_message"] == "Fix server startup"
    assert captured["method"] == "GET"
    assert captured["url"].endswith("/services/srv-123456/deploys")
    assert captured["params"] == {"limit": 10}


def test_render_logs_filters_by_owner_and_resource_array_and_redacts_secrets(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    captured = {}
    def fake_http(method, url, **kwargs):
        captured.update({"method": method, "url": url, **kwargs})
        return {
            "hasMore": True,
            "logs": [{
                "id": "log-1",
                "timestamp": "2026-12-05T10:00:00Z",
                "message": 'API_KEY="sk-proj-abcdefghijklmnopqrstuvwxyz0123456789"',
                "labels": [{"name": "level", "value": "error"}],
            }],
        }
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._render_logs(
        "test-token",
        {"owner_id": "owner-12345", "service_id": "srv-123456", "lookback_minutes": 30, "limit": 50},
    )

    assert result["success"] is True
    assert result["has_more"] is True
    assert "[REDACTED]" in result["logs"][0]["message"]
    assert captured["params"]["ownerId"] == "owner-12345"
    assert captured["params"]["resource"] == ["srv-123456"]
    assert captured["params"]["limit"] == 50


def test_render_logs_rejects_invalid_time_window_and_never_calls_api(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    called = {"value": False}
    def fake_http(*args, **kwargs):
        called["value"] = True
        return {}
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    with pytest.raises(ValueError, match="période"):
        executor._render_logs(
            "test-token",
            {"owner_id": "owner-12345", "service_id": "srv-123456", "lookback_minutes": 500, "limit": 50},
        )
    assert called["value"] is False


def test_github_list_workflow_runs_returns_status_and_branch(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    captured = {}
    def fake_http(method, url, **kwargs):
        captured.update({"method": method, "url": url, **kwargs})
        return {"workflow_runs": [{
            "id": 123,
            "name": "Backend CI",
            "workflow_id": 9,
            "status": "completed",
            "conclusion": "success",
            "event": "push",
            "head_branch": "main",
            "run_number": 42,
            "head_sha": "abc123",
            "html_url": "https://github.com/demo/public/actions/runs/123",
        }]}
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._github_list_workflow_runs(
        "test-token", {"repository": "demo/public", "branch": "main", "limit": 10}
    )

    assert result["success"] is True
    assert result["workflow_runs"][0]["conclusion"] == "success"
    assert result["workflow_runs"][0]["branch"] == "main"
    assert captured["params"] == {"per_page": 10, "branch": "main"}


def test_github_list_pull_requests_returns_branch_pair(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(plugins, "_http_json", lambda *args, **kwargs: [{
        "number": 7, "title": "Fix chat", "state": "open", "draft": False,
        "head": {"ref": "fix/chat"}, "base": {"ref": "main"},
        "user": {"login": "developer"},
        "html_url": "https://github.com/demo/public/pull/7",
    }])

    result = executor._github_list_pull_requests(
        "test-token", {"repository": "demo/public", "state": "open", "limit": 10}
    )

    assert result["success"] is True
    assert result["pull_requests"][0]["head_branch"] == "fix/chat"
    assert result["pull_requests"][0]["base_branch"] == "main"


def test_supabase_list_functions_exposes_security_definer_metadata(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    captured = {}
    def fake_http(method, url, **kwargs):
        query = kwargs["json"]["query"]
        captured["query"] = query
        return [{
            "name": "refresh_inventory",
            "arguments": "",
            "returns": "trigger",
            "language": "plpgsql",
            "security_definer": True,
            "kind": "f",
        }]
    monkeypatch.setattr(plugins, "_http_json", fake_http)

    result = executor._supabase_list_functions(
        "test-token", {"project_ref": "abcdefghijklmnopqrst", "schema": "public"}
    )

    assert result["success"] is True
    assert result["functions"][0]["security_definer"] is True
    assert "pg_get_function_identity_arguments" in captured["query"]
    assert "p.prosecdef" in captured["query"]


def test_supabase_list_triggers_returns_action_and_timing(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(plugins, "_http_json", lambda *args, **kwargs: [{
        "trigger_name": "set_updated_at",
        "event_object_table": "customers",
        "event_manipulation": "UPDATE",
        "action_timing": "BEFORE",
        "action_orientation": "ROW",
        "action_statement": "EXECUTE FUNCTION public.set_updated_at()",
    }])

    result = executor._supabase_list_triggers(
        "test-token", {"project_ref": "abcdefghijklmnopqrst", "schema": "public"}
    )

    assert result["success"] is True
    assert result["triggers"][0]["table"] == "customers"
    assert result["triggers"][0]["timing"] == "BEFORE"


def test_plugin_tool_results_are_bounded_before_returning_to_the_model():
    result = OriaPluginToolExecutor._limit_model_result({
        "success": True,
        "count": 1,
        "body_text": "x" * 50_000,
    })

    assert result["success"] is True
    assert result["truncated"] is True
    assert len(result["preview"]) < OriaPluginToolExecutor.MAX_MODEL_RESULT_CHARS
    assert "partielle" in result["note"]



def test_gmail_send_tool_requires_explicit_send_intent_and_dedicated_scope(monkeypatch):
    read_scope = "https://www.googleapis.com/auth/gmail.readonly"
    send_scope = "https://www.googleapis.com/auth/gmail.send"
    monkeypatch.setattr(
        plugins,
        "list_connections",
        lambda user_id: [{"provider": "google", "status": "connected", "scopes": [read_scope, send_scope]}],
    )
    executor = OriaPluginToolExecutor("user-1")

    names = {tool["name"] for tool in executor.tools_for_message(
        "Envoie un e-mail via Gmail à client@example.com."
    )}
    assert "gmail_prepare_send" in names
    assert "gmail_prepare_send" not in {
        tool["name"] for tool in executor.tools_for_message(
            "Comment envoyer un e-mail avec Gmail ?"
        )
    }


def test_gmail_send_tool_is_hidden_without_the_incremental_send_scope(monkeypatch):
    monkeypatch.setattr(
        plugins,
        "list_connections",
        lambda user_id: [{
            "provider": "google", "status": "connected",
            "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
        }],
    )
    executor = OriaPluginToolExecutor("user-1")

    names = {tool["name"] for tool in executor.tools_for_message(
        "Envoie un e-mail via Gmail à client@example.com."
    )}
    assert "gmail_prepare_send" not in names


def test_gmail_prepare_send_tool_creates_a_proposal_but_does_not_send(monkeypatch):
    executor = OriaPluginToolExecutor("user-1")
    monkeypatch.setattr(
        executor, "_connection_credentials",
        lambda provider: {"access_token": "test-token"},
    )
    monkeypatch.setattr(
        plugins, "_connection_row",
        lambda user_id, provider: {
            "user_id": user_id, "provider": provider, "status": "connected",
            "scopes": ["https://www.googleapis.com/auth/gmail.send"],
        },
    )
    monkeypatch.setattr(executor, "_audit_start", lambda provider, name: "audit-1")
    monkeypatch.setattr(executor, "_audit_finish", lambda audit_id, **kwargs: None)
    created = {}
    monkeypatch.setattr(
        "app.services.oria_plugin_tools.plugin_actions.prepare_gmail_send_action",
        lambda **kwargs: created.update(kwargs) or {
            "id": "pending-1", "expires_at": "2030-01-01T00:00:00Z",
        },
    )

    result = executor.execute("gmail_prepare_send", {
        "to": "client@example.com", "cc": None, "bcc": None,
        "subject": "Test", "body": "Hello",
    })

    assert result["success"] is True
    assert result["action_prepared"] is True
    assert result["action_id"] == "pending-1"
    assert created["user_id"] == "user-1"



def test_gmail_send_detector_distinguishes_a_direct_send_from_a_question():
    from app.services.oria_plugin_tools import gmail_send_requested

    assert gmail_send_requested("Envoie un e-mail via Gmail à client@example.com.")
    assert gmail_send_requested("Peux-tu envoyer un e-mail depuis Gmail ?")
    assert gmail_send_requested("Prépare un message Gmail pour le client.")
    assert not gmail_send_requested("Comment envoyer un e-mail avec Gmail ?")
    assert not gmail_send_requested("Explique-moi les permissions Gmail.")


def test_gmail_send_request_without_scope_exposes_no_google_tools(monkeypatch):
    monkeypatch.setattr(
        plugins, "list_connections",
        lambda user_id: [
            {"provider": "google", "status": "connected",
             "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]},
        ],
    )
    executor = OriaPluginToolExecutor("user-1")
    assert executor.tools_for_message("Envoie un e-mail via Gmail à client@example.com.") == []


def test_plugin_write_intent_detector_matches_the_three_new_confirmed_connectors():
    assert plugin_tools_requested("Crée une nouvelle branche sur GitHub.") is True
    assert plugin_tools_requested("Ouvre une Pull Request sur GitHub.") is True
    assert plugin_tools_requested("Ajoute une colonne à ma base Supabase.") is True
    assert plugin_tools_requested("Déploie mon service Render.") is True
    assert plugin_tools_requested("Comment déployer un service Render ?") is False


def test_write_action_tools_are_exposed_only_for_direct_provider_write_intent(monkeypatch):
    monkeypatch.setattr(
        plugins, "list_connections",
        lambda user_id: [
            {"provider": "github", "status": "connected", "scopes": []},
            {"provider": "supabase", "status": "connected", "scopes": []},
            {"provider": "render", "status": "connected", "scopes": []},
        ],
    )
    executor = OriaPluginToolExecutor("user-1")
    scenarios = [
        ("Crée une nouvelle branche sur GitHub.", "github_prepare_branch_changes"),
        ("Ouvre une Pull Request sur GitHub.", "github_prepare_pull_request"),
        ("Ajoute une colonne à ma base Supabase.", "supabase_prepare_ddl"),
        ("Déploie mon service Render.", "render_prepare_deploy"),
    ]
    for message, expected_tool in scenarios:
        names = {tool["name"] for tool in executor.tools_for_message(message)}
        assert expected_tool in names

    educational = {tool["name"] for tool in executor.tools_for_message(
        "Comment déployer un service Render ?"
    )}
    assert "render_prepare_deploy" not in educational
