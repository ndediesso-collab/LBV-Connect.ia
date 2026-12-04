import os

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
import pytest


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
    MAX_CALLS_PER_TURN = 6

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

    result, usage, web_calls = service._complete_plugin_tool_calls(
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
    assert plugin_tools_requested("Vérifie mes déploiements sur Render.") is False

def test_shared_group_plugin_consent_rejects_negated_and_non_affirmative_phrases():
    from app.services.oria_plugin_tools import plugin_group_share_confirmed

    assert plugin_group_share_confirmed("Consulte Gmail et partage avec le groupe")
    assert not plugin_group_share_confirmed("Consulte Gmail mais ne partage pas avec le groupe")
    assert not plugin_group_share_confirmed("Consulte Gmail, je ne veux pas partager avec le groupe")
    assert not plugin_group_share_confirmed("Consulte Gmail sans partage avec le groupe")
    assert not plugin_group_share_confirmed("Consulte Gmail, pas de partage avec le groupe")



def test_openrouter_plugin_tool_models_must_belong_to_active_pack(monkeypatch):
    monkeypatch.setattr(
        plugins, "list_connections",
        lambda user_id: [{"provider": "google", "status": "connected"}],
    )
    executor = OriaPluginToolExecutor("member-a")

    light_tools = executor.tools_for_openrouter_message(
        "Consulte mes mails Gmail", model="anthropic/claude-haiku-5.5",
        pack_id="light_pack", oria_model="claude-haiku-5.5",
    )
    assert light_tools

    with pytest.raises(ValueError, match="pack ORIA actif"):
        executor.tools_for_openrouter_message(
            "Consulte mes mails Gmail", model="anthropic/claude-sonnet-5.5",
            pack_id="intermediate_pack", oria_model="claude-sonnet-5.5",
        )

    with pytest.raises(ValueError, match="ne prend pas encore en charge"):
        executor.tools_for_openrouter_message(
            "Consulte mes mails Gmail", model="google/gemini-3.8-flash",
            pack_id="pro_pack", oria_model="gemini-3.8-flash",
        )

    pro_tools = executor.tools_for_openrouter_message(
        "Consulte mes mails Gmail", model="anthropic/claude-sonnet-5.5",
        pack_id="pro_pack", oria_model="claude-sonnet-5.5",
    )
    assert pro_tools


def test_openrouter_plugin_rejects_mismatched_oria_and_provider_model():
    executor = OriaPluginToolExecutor("member-a")
    with pytest.raises(ValueError, match="Correspondance"):
        executor.tools_for_openrouter_message(
            "Consulte mes mails Gmail", model="anthropic/claude-haiku-5.5",
            pack_id="pro_pack", oria_model="claude-sonnet-5.5",
        )


def test_openrouter_google_slug_is_selectable_only_when_in_the_active_pack():
    from app.config.credit_costs import (
        OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK,
        OPENROUTER_CHAT_MODEL_IDS,
    )
    from app.services.chat_provider_router import select_chat_model

    selected = select_chat_model(
        oria_model="gemini-3.5-flash-lite",
        pack_id="intermediate_pack",
        allowed_models_by_pack=OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK,
        openai_model_ids={},
        openrouter_model_ids=OPENROUTER_CHAT_MODEL_IDS,
        environ={"ORIA_OPENAI_ENABLED": "0", "ORIA_OPENROUTER_ENABLED": "1"},
    )
    assert selected.api_model == "google/gemini-3.5-flash-lite"
    assert selected.pack_id == "intermediate_pack"

    with pytest.raises(Exception, match="indisponible pour ce pack"):
        select_chat_model(
            oria_model="claude-sonnet-5.5",
            pack_id="intermediate_pack",
            allowed_models_by_pack=OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK,
            openai_model_ids={},
            openrouter_model_ids=OPENROUTER_CHAT_MODEL_IDS,
            environ={"ORIA_OPENAI_ENABLED": "0", "ORIA_OPENROUTER_ENABLED": "1"},
        )
