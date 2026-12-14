from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.repositories.supabase_credit_repository import InsufficientCreditsForActionError
from app.services.oria_plugin_billing import (
    OriaPluginBillingExtension,
    PluginBillingLimitReached,
)
from app.services.token_billing_service import (
    OpenRouterTokenBillingService,
    TokenBillingService,
)


class FakeCreditRepository:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def extend_credit_reservation(self, **kwargs):
        if self.error is not None:
            raise self.error
        self.calls.append(kwargs)
        return object()


def make_session(repository, *, provider="openai"):
    return OriaPluginBillingExtension(
        repository=repository,
        user_id="user-1",
        reservation_id="reservation-1",
        provider=provider,
        model="gpt-6-luna" if provider == "openai" else "anthropic/claude-sonnet-4",
        max_output_tokens=2048,
        initial_reserved_credits=100,
        web_enabled=False,
    )


def test_openai_continuation_extends_the_same_reservation(monkeypatch):
    repository = FakeCreditRepository()
    session = make_session(repository)

    monkeypatch.setattr(
        TokenBillingService,
        "estimate_reservation",
        staticmethod(lambda **kwargs: (75, Decimal("12.50"))),
    )

    session.reserve_next_call(estimated_input_tokens=1200)

    assert len(repository.calls) == 1
    call = repository.calls[0]
    assert call["user_id"] == "user-1"
    assert call["reference_id"] == "reservation-1"
    assert call["amount"] == 75
    assert call["api_reservation_xaf"] == Decimal("12.50")
    assert call["extension_id"]
    assert session.total_reserved_credits == 175
    assert session.extensions_count == 1


def test_openrouter_continuation_uses_provider_quote(monkeypatch):
    repository = FakeCreditRepository()
    session = make_session(repository, provider="openrouter")
    quote = SimpleNamespace(
        reserved_credits=90,
        reserved_api_cost_xaf=Decimal("18.75"),
    )
    captured = {}

    def estimate(**kwargs):
        captured.update(kwargs)
        return quote

    monkeypatch.setattr(OpenRouterTokenBillingService, "estimate_reservation", estimate)

    session.reserve_next_call(estimated_input_tokens=2400)

    assert captured["provider_model"] == "anthropic/claude-sonnet-4"
    assert captured["estimated_input_tokens"] == 2400
    assert captured["max_output_tokens"] == 2048
    assert repository.calls[0]["amount"] == 90
    assert repository.calls[0]["api_reservation_xaf"] == Decimal("18.75")
    assert session.total_reserved_credits == 190


def test_insufficient_wallet_stops_before_next_provider_call(monkeypatch):
    repository = FakeCreditRepository(
        InsufficientCreditsForActionError(reason="credits")
    )
    session = make_session(repository)
    monkeypatch.setattr(
        TokenBillingService,
        "estimate_reservation",
        staticmethod(lambda **kwargs: (80, Decimal("5.00"))),
    )

    with pytest.raises(PluginBillingLimitReached) as error:
        session.reserve_next_call(estimated_input_tokens=900)

    assert error.value.reason == "credits"
    assert session.interrupted
    assert session.extensions_count == 0
    assert session.total_reserved_credits == 100
    assert "solde ne permet plus" in session.stop_message
    with pytest.raises(PluginBillingLimitReached):
        session.reserve_next_call(estimated_input_tokens=900)


def test_insufficient_api_budget_has_a_distinct_stop_reason(monkeypatch):
    repository = FakeCreditRepository(
        InsufficientCreditsForActionError(reason="api_budget")
    )
    session = make_session(repository)
    monkeypatch.setattr(
        TokenBillingService,
        "estimate_reservation",
        staticmethod(lambda **kwargs: (80, Decimal("5.00"))),
    )

    with pytest.raises(PluginBillingLimitReached) as error:
        session.reserve_next_call(estimated_input_tokens=900)

    assert error.value.reason == "api_budget"
    assert session.interrupted_reason == "api_budget"
    assert "budget d'utilisation de l'IA" in session.stop_message


def test_stop_message_lists_results_already_received():
    repository = FakeCreditRepository(
        InsufficientCreditsForActionError()
    )
    session = make_session(repository)
    session.record_tool_result("github_create_pull_request", {"success": True})
    session.record_tool_result("supabase_list_tables", {"success": False})

    with pytest.raises(PluginBillingLimitReached):
        session.reserve_next_call(estimated_input_tokens=1000)

    assert "github create pull request : résultat obtenu" in session.stop_message
    assert "supabase list tables : action non aboutie" in session.stop_message


def test_stop_message_keeps_all_completed_actions_up_to_the_message_limit():
    session = make_session(FakeCreditRepository())
    for index in range(20):
        session.record_tool_result(f"github_action_{index}", {"success": True})
    session.record_tool_result("github_action_over_limit", {"success": True})

    assert "github action 0 : résultat obtenu" in session.stop_message
    assert "github action 19 : résultat obtenu" in session.stop_message
    assert "github action over limit" not in session.stop_message



def _openai_usage():
    return {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14}


class _OpenAIResponses:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


class _OpenAIPluginExecutor:
    MAX_CALLS_PER_TURN = 20

    def __init__(self):
        self.calls = []

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return {"success": True, "record_count": 1}


class _BillingSession:
    def __init__(self, *, stop=False):
        self.reservations = []
        self.actions = []
        self.interrupted_reason = None
        self.stop = stop

    @property
    def interrupted(self):
        return self.interrupted_reason is not None

    @property
    def stop_message(self):
        return "Arrêt propre : crédits insuffisants."

    def reserve_next_call(self, *, estimated_input_tokens):
        self.reservations.append(estimated_input_tokens)
        if self.stop:
            self.interrupted_reason = "credits"
            raise PluginBillingLimitReached("credits")

    def record_tool_result(self, tool_name, result):
        self.actions.append((tool_name, result))


def _openai_tool_response(index):
    return {
        "id": f"openai-tool-{index}",
        "model": "gpt-6-luna",
        "output": [{
            "type": "function_call",
            "call_id": f"call-{index}",
            "name": "github_list_public_repositories",
            "arguments": "{}",
        }],
        "usage": _openai_usage(),
    }


def test_openai_plugin_loop_executes_eight_actions_in_one_message(monkeypatch):
    from types import SimpleNamespace
    from app.services.openai_service import OpenAIService

    final = {
        "id": "openai-final",
        "model": "gpt-6-luna",
        "output": [{"type": "message"}],
        "output_text": "Terminé après huit actions.",
        "usage": _openai_usage(),
    }
    responses = _OpenAIResponses(
        [_openai_tool_response(i) for i in range(7)] + [final]
    )
    service = OpenAIService(
        client=SimpleNamespace(responses=responses),
        async_client=object(),
    )
    executor = _OpenAIPluginExecutor()
    billing = _BillingSession()

    result, usage, _, parts = service._complete_plugin_tool_calls(
        response=_openai_tool_response(99),
        request={"model": "gpt-6-luna", "input": [{"role": "user", "content": "x"}]},
        executor=executor,
        allowed_tool_names={"github_list_public_repositories"},
        web=False,
        plugin_billing=billing,
    )

    # Initial response, seven tool continuations and one final response.
    assert result is final
    assert len(parts) == 9
    assert len(responses.requests) == 8
    assert len(executor.calls) == 8  # eight tool actions in one message
    assert len(billing.reservations) == 8
    assert usage["total_tokens"] == 126


def test_openai_plugin_loop_does_not_call_provider_when_extension_is_refused():
    from types import SimpleNamespace
    from app.services.openai_service import OpenAIService

    responses = _OpenAIResponses([])
    service = OpenAIService(
        client=SimpleNamespace(responses=responses),
        async_client=object(),
    )
    executor = _OpenAIPluginExecutor()
    billing = _BillingSession(stop=True)

    current, usage, _, parts = service._complete_plugin_tool_calls(
        response=_openai_tool_response(0),
        request={"model": "gpt-6-luna", "input": [{"role": "user", "content": "x"}]},
        executor=executor,
        allowed_tool_names={"github_list_public_repositories"},
        web=False,
        plugin_billing=billing,
    )

    assert current["id"] == "openai-tool-0"
    assert len(parts) == 1
    assert len(responses.requests) == 0
    assert billing.interrupted_reason == "credits"
    assert len(executor.calls) == 1
    assert usage["total_tokens"] == 14
