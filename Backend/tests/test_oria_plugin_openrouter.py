import json
import os
from decimal import Decimal

os.environ.setdefault("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("OPENAI_KEY", "sk-test-only")
os.environ.setdefault(
    "SUPABASE_SERVICE_ROLE_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJzZXJ2aWNlX3JvbGUiLCJyb2xlIjoic2VydmljZV9yb2xlIn0.signature",
)

from app.services.openrouter_chat_service import OpenRouterChatService


class _Response:
    def __init__(self, value):
        self.value = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=-1):
        return self.value[:limit]


class _Executor:
    MAX_CALLS_PER_TURN = 20

    def __init__(self, user_id):
        self.user_id = user_id
        self.calls = []

    def tools_for_message(self, message):
        return [{
            "type": "function",
            "name": "github_list_public_repositories",
            "description": "List public repositories.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {"username": {"type": ["string", "null"]}},
                "required": ["username"],
                "additionalProperties": False,
            },
        }]

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return {"success": True, "count": 1, "repositories": [{"name": "demo/repo"}]}


def _usage(input_tokens, output_tokens, cost):
    return {
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "prompt_tokens_details": {"cached_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": 0},
        "cost": cost,
    }


def _tool_call_response():
    return {
        "id": "or-tool-1",
        "model": "openai/gpt-6-luna",
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "github_list_public_repositories",
                        "arguments": '{"username":"demo"}',
                    },
                }],
            },
        }],
        "usage": _usage(10, 4, 0.001),
    }


def _final_response():
    return {
        "id": "or-final-2",
        "model": "openai/gpt-6-luna",
        "choices": [{
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": "J'ai trouvé le dépôt demo/repo."},
        }],
        "usage": _usage(20, 8, 0.002),
    }


def test_openrouter_build_request_converts_plugin_schemas_and_combines_web_tools(monkeypatch):
    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    service = OpenRouterChatService(
        api_key="test",
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )
    payload = service.build_request(
        model="openai/gpt-6-luna", message="Analyse ce dépôt GitHub.",
        web=True, plugin_user_id="user-1",
    )
    functions = [item for item in payload["tools"] if item.get("type") == "function"]
    assert len(functions) == 1
    assert functions[0]["function"]["name"] == "github_list_public_repositories"
    assert functions[0]["function"]["strict"] is True
    assert any(item.get("type") == "openrouter:web_search" for item in payload["tools"])
    assert payload["max_tool_calls"] == 23
    assert payload["messages"][0]["role"] == "system"


def test_openrouter_executes_plugin_tool_calls_and_aggregates_each_paid_round(monkeypatch):
    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    responses = [_tool_call_response(), _final_response()]
    service = OpenRouterChatService(
        api_key="test",
        opener=lambda *args, **kwargs: _Response(responses.pop(0)),
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )
    result = service.chat(
        model="openai/gpt-6-luna", message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
    )
    assert result["message"] == "J'ai trouvé le dépôt demo/repo."
    assert result["plugin_tool_calls"] == 1
    assert len(result["provider_usage_parts"]) == 2
    assert [part["request_id"] for part in result["provider_usage_parts"]] == [
        "or-tool-1", "or-final-2",
    ]
    assert [part["reported_cost_usd"] for part in result["provider_usage_parts"]] == [
        "0.001", "0.002",
    ]
    assert result["usage"]["input_tokens"] == 30
    assert result["usage"]["output_tokens"] == 12
    assert result["usage"]["total_tokens"] == 42
    assert Decimal(result["provider_cost_usd"]) == Decimal("0.003")
    assert result["provider_usage"]["request_id"] == "or-final-2"
    assert result["citations"] == []


def test_openrouter_plugin_request_without_connected_tool_never_claims_access(monkeypatch):
    class _Disconnected:
        MAX_CALLS_PER_TURN = 20

        def __init__(self, user_id):
            pass

        def tools_for_message(self, message):
            return []

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Disconnected)
    service = OpenRouterChatService(
        api_key="test",
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )
    payload = service.build_request(
        model="openai/gpt-6-luna", message="Ouvre mon dépôt GitHub.",
        plugin_user_id="user-1",
    )
    assert not any(item.get("type") == "function" for item in payload.get("tools", []))
    assert "aucun outil de lecture correspondant" in payload["messages"][0]["content"].lower()



def test_openrouter_plugin_billing_rejects_a_missing_intermediate_provider_cost(monkeypatch):
    from copy import deepcopy
    import pytest
    from app.services.token_billing_service import (
        OpenRouterCostUnavailableError,
        OpenRouterTokenBillingService,
    )

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    responses = [_tool_call_response(), _final_response()]
    service = OpenRouterChatService(
        api_key="test",
        opener=lambda *args, **kwargs: _Response(responses.pop(0)),
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )
    result = service.chat(
        model="openai/gpt-6-luna", message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
    )
    incomplete = deepcopy(result)
    incomplete["provider_usage_parts"][0]["reported_cost_usd"] = None

    with pytest.raises(OpenRouterCostUnavailableError):
        OpenRouterTokenBillingService.calculate(incomplete)


def test_openrouter_plugin_billing_returns_each_unique_provider_request_id(monkeypatch):
    from app.services.token_billing_service import OpenRouterTokenBillingService

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    responses = [_tool_call_response(), _final_response()]
    service = OpenRouterChatService(
        api_key="test",
        opener=lambda *args, **kwargs: _Response(responses.pop(0)),
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )
    result = service.chat(
        model="openai/gpt-6-luna", message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
    )
    billing = OpenRouterTokenBillingService.calculate(result)
    assert billing.request_ids == ("or-tool-1", "or-final-2")
    assert billing.total_cost_usd == Decimal("0.003")


def test_openrouter_plugin_stream_preserves_each_paid_request_for_settlement(monkeypatch):
    from app.services.token_billing_service import OpenRouterTokenBillingService

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    responses = [_tool_call_response(), _final_response()]
    service = OpenRouterChatService(
        api_key="test",
        opener=lambda *args, **kwargs: _Response(responses.pop(0)),
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )

    events = list(service.chat_stream(
        model="openai/gpt-6-luna",
        message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
        generation_id="generation-1",
    ))
    usage_event = next(event for event in events if event.get("type") == "usage")

    assert len(usage_event["provider_usage_parts"]) == 2
    billing = OpenRouterTokenBillingService.calculate(usage_event)
    assert billing.request_ids == ("or-tool-1", "or-final-2")
    assert billing.total_cost_usd == Decimal("0.003")
    assert billing.total_tokens == 42



class _PluginBillingSession:
    def __init__(self, *, refuse=False):
        self.reservations = []
        self.actions = []
        self.interrupted_reason = None
        self.refuse = refuse

    @property
    def interrupted(self):
        return self.interrupted_reason is not None

    @property
    def stop_message(self):
        return "Arrêt propre : crédits insuffisants."

    def reserve_next_call(self, *, estimated_input_tokens):
        self.reservations.append(estimated_input_tokens)
        if self.refuse:
            from app.services.oria_plugin_billing import PluginBillingLimitReached
            self.interrupted_reason = "credits"
            raise PluginBillingLimitReached("credits")

    def mark_interrupted(self, reason):
        self.interrupted_reason = reason

    def record_tool_result(self, tool_name, result):
        self.actions.append((tool_name, result))


def test_openrouter_plugin_loop_can_exceed_five_provider_responses(monkeypatch):
    from copy import deepcopy

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    responses = []
    for index in range(8):
        item = deepcopy(_tool_call_response())
        item["id"] = f"or-tool-{index}"
        item["choices"][0]["message"]["tool_calls"][0]["id"] = f"call-{index}"
        responses.append(item)
    responses.append(_final_response())
    billing = _PluginBillingSession()
    opened = []

    def opener(*args, **kwargs):
        opened.append(True)
        return _Response(responses.pop(0))

    service = OpenRouterChatService(
        api_key="test",
        opener=opener,
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )

    result = service.chat(
        model="openai/gpt-6-luna",
        message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
        plugin_billing=billing,
    )

    assert result["message"] == "J'ai trouvé le dépôt demo/repo."
    assert result["plugin_tool_calls"] == 8
    assert len(result["provider_usage_parts"]) == 9
    assert len(opened) == 9  # Initial response plus eight continuation responses.
    assert len(billing.reservations) == 8
    assert len(billing.actions) == 8


def test_openrouter_plugin_loop_does_not_call_provider_when_extension_is_refused(monkeypatch):
    from app.services.oria_plugin_billing import PluginBillingLimitReached

    monkeypatch.setattr("app.services.openrouter_chat_service.OriaPluginToolExecutor", _Executor)
    opened = []
    billing = _PluginBillingSession(refuse=True)

    def opener(*args, **kwargs):
        opened.append(True)
        return _Response(_tool_call_response())

    service = OpenRouterChatService(
        api_key="test",
        opener=opener,
        capabilities_by_model={
            "openai/gpt-6-luna": {
                "reasoning_efforts": {"fast": None, "balanced": "medium", "deep": "high"},
                "web_search": True, "images": True, "tool_calling": True,
            }
        },
        prompt_builder=lambda **kwargs: kwargs["message"],
    )

    result = service.chat(
        model="openai/gpt-6-luna",
        message="Analyse mon dépôt GitHub.",
        plugin_user_id="user-1",
        plugin_billing=billing,
    )

    assert result["message"] == "Arrêt propre : crédits insuffisants."
    assert result["plugin_execution_status"] == "interrupted"
    assert result["plugin_stop_reason"] == "credits"
    assert len(result["provider_usage_parts"]) == 1
    assert len(opened) == 1
    assert len(billing.reservations) == 1
    assert len(billing.actions) == 1
