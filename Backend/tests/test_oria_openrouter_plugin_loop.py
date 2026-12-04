from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.services.oria_openrouter_plugin_loop import execute_openrouter_plugin_chat
from app.services.openrouter_chat_service import OpenRouterBillingUncertainError
from app.services.token_billing_service import OpenRouterTokenBillingService


class _Response:
    def __init__(self, body: dict):
        self.body = json.dumps(body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit):
        return self.body


class _Service:
    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads = []

    def build_request(self, **kwargs):
        return {"messages": [{"role": "user", "content": kwargs["message"]}]}

    def _request(self, payload):
        self.payloads.append(json.loads(json.dumps(payload)))
        return _Response(self.responses.pop(0))

    @staticmethod
    def _extract_choice(body):
        return body["choices"][0]


class _Executor:
    MAX_CALLS_PER_TURN = 6

    def __init__(self):
        self.executed = []

    def execute(self, name, arguments):
        self.executed.append((name, arguments))
        return {"success": True, "count": 1, "messages": [{"id": "m1"}]}


def _usage(cost: str, input_tokens: int = 10, output_tokens: int = 4):
    return {
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "cost": cost,
    }


def _function_response(response_id: str, *, tool_calls=None, content=None, cost="0.001"):
    return {
        "id": response_id,
        "model": "anthropic/claude-haiku-5.5",
        "choices": [{
            "finish_reason": "tool_calls" if tool_calls else "stop",
            "message": {
                "role": "assistant",
                "content": content,
                **({"tool_calls": tool_calls} if tool_calls else {}),
            },
        }],
        "usage": _usage(cost),
    }


def _call(call_id="call-1", name="gmail_search_messages", arguments='{"query":"invoice","max_results":2}'):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def _tools():
    return [{
        "type": "function",
        "function": {
            "name": "gmail_search_messages",
            "description": "Search messages",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
                "required": ["query", "max_results"],
                "additionalProperties": False,
            },
        },
    }]


def _run(monkeypatch, service, executor):
    monkeypatch.setattr(
        "app.services.oria_openrouter_plugin_loop.OriaPluginToolExecutor",
        lambda _user_id: executor,
    )
    monkeypatch.setattr(
        executor, "tools_for_openrouter_message",
        lambda message, model, pack_id, oria_model: _tools(), raising=False,
    )
    return execute_openrouter_plugin_chat(
        service, user_id="user-1", model="anthropic/claude-haiku-5.5",
        message="Consulte mes mails Gmail", reasoning_mode="balanced",
        pack_id="light_pack", oria_model="claude-haiku-5.5",
        max_completion_tokens=1024,
    )


def test_openrouter_executes_plugin_calls_and_aggregates_provider_charges(monkeypatch):
    first = _function_response("resp-1", tool_calls=[_call()])
    reasoning_details = [{"type": "reasoning.encrypted", "data": "opaque"}]
    first["choices"][0]["message"]["reasoning_details"] = reasoning_details
    service = _Service([
        first,
        _function_response("resp-2", content="J'ai trouvé une facture."),
    ])
    executor = _Executor()
    result = _run(monkeypatch, service, executor)
    assert result["message"] == "J'ai trouvé une facture."
    assert result["request_ids"] == ["resp-1", "resp-2"]
    assert result["provider_usage"]["input_tokens"] == 20
    assert result["provider_cost_usd"] == "0.002"
    assert executor.executed == [("gmail_search_messages", {"query": "invoice", "max_results": 2})]
    assert service.payloads[0]["tool_choice"] == "required"
    assert service.payloads[1]["tool_choice"] == "auto"
    assert service.payloads[1]["messages"][-1]["role"] == "tool"
    assert service.payloads[1]["messages"][-2]["reasoning_details"] == reasoning_details


def test_openrouter_refuses_malformed_tool_arguments_without_execution(monkeypatch):
    service = _Service([
        _function_response("resp-1", tool_calls=[_call(arguments='["not","an","object"]')]),
        _function_response("resp-2", content="Je n'ai pas pu lire les arguments."),
    ])
    executor = _Executor()
    result = _run(monkeypatch, service, executor)
    assert result["message"] == "Je n'ai pas pu lire les arguments."
    assert executor.executed == []
    assert "doivent être un objet JSON" in service.payloads[1]["messages"][-1]["content"]


def test_openrouter_fails_closed_when_provider_cost_is_zero(monkeypatch):
    service = _Service([_function_response("resp-1", tool_calls=[_call()], cost="0")])
    executor = _Executor()
    with pytest.raises(OpenRouterBillingUncertainError):
        _run(monkeypatch, service, executor)
    assert executor.executed == []


def test_openrouter_limits_tool_calls_to_six(monkeypatch):
    service = _Service([_function_response("resp-1", tool_calls=[_call(f"c{i}") for i in range(7)])])
    executor = _Executor()
    result = _run(monkeypatch, service, executor)
    assert "limite de consultations" in result["message"]
    assert executor.executed == []


def test_aggregated_usage_can_be_settled_by_existing_openrouter_billing():
    composite = json.dumps(["resp-1", "resp-2"], separators=(",", ":"))
    result = {
        "model": "anthropic/claude-haiku-5.5",
        "response_id": composite,
        "provider_cost_usd": "0.002",
        "provider_usage": {
            "provider": "openrouter", "model": "anthropic/claude-haiku-5.5",
            "request_id": composite, "input_tokens": 20, "output_tokens": 8,
            "cached_input_tokens": 0, "cache_write_tokens": 0,
            "reasoning_tokens": 0, "total_tokens": 28,
            "web_search_requests": 0, "reported_cost_usd": "0.002",
            "reconciliation_required": False,
        },
    }
    billing = OpenRouterTokenBillingService.calculate(result)
    assert billing.request_ids == (composite,)
    assert billing.total_cost_usd == Decimal("0.002")

def test_shared_group_plugin_requires_explicit_share_phrase():
    from app.services.oria_plugin_tools import plugin_group_share_confirmed

    assert plugin_group_share_confirmed("Consulte Gmail et partage avec le groupe")
    assert not plugin_group_share_confirmed("Consulte Gmail")

def test_openrouter_plugin_final_answer_respects_collaborative_storage_limit(monkeypatch):
    from app.services.oria_openrouter_plugin_loop import MAX_FINAL_CHARS

    service = _Service([
        _function_response("resp-start", tool_calls=[_call()]),
        _function_response("resp-long", content="x" * 5_000),
    ])
    executor = _Executor()
    result = _run(monkeypatch, service, executor)

    assert MAX_FINAL_CHARS <= 4_000
    assert len(result["message"]) == MAX_FINAL_CHARS
