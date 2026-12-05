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
