from __future__ import annotations

import pytest

from app.services.oria_code_provider_service import (
    CodeProviderConfigurationError,
    resolve_code_model,
)


def _provider(monkeypatch, provider: str):
    monkeypatch.setenv("ORIA_OPENAI_ENABLED", "1" if provider == "openai" else "0")
    monkeypatch.setenv("ORIA_OPENROUTER_ENABLED", "1" if provider == "openrouter" else "0")
    monkeypatch.delenv("ORIA_CODE_AGENT_MODEL", raising=False)
    for pack in ("LIGHT_PACK", "INTERMEDIATE_PACK", "PRO_PACK", "BUSINESS_PACK"):
        monkeypatch.delenv(f"ORIA_CODE_AGENT_MODEL_{provider.upper()}_{pack}", raising=False)


def test_openai_agent_model_is_selected_from_active_pack(monkeypatch):
    _provider(monkeypatch, "openai")
    expected = {
        "light_pack": "luna",
        "intermediate_pack": "gpt-5",
        "pro_pack": "gpt-5.6-terra",
        "business_pack": "gpt-6-astra",
    }
    for pack_id, logical_model in expected.items():
        selected = resolve_code_model(pack_id)
        assert selected.provider.value == "openai"
        assert selected.pack_id == pack_id
        assert selected.oria_model == logical_model


def test_openrouter_agent_model_is_selected_from_active_pack(monkeypatch):
    _provider(monkeypatch, "openrouter")
    expected = {
        "light_pack": ("claude-haiku-5.5", "anthropic/claude-haiku-5.5"),
        "intermediate_pack": ("gpt-5", "openai/gpt-5"),
        "pro_pack": ("claude-sonnet-5.5", "anthropic/claude-sonnet-5.5"),
        "business_pack": ("claude-opus-5.5", "anthropic/claude-opus-5.5"),
    }
    for pack_id, (logical_model, api_model) in expected.items():
        selected = resolve_code_model(pack_id)
        assert selected.provider.value == "openrouter"
        assert selected.pack_id == pack_id
        assert selected.oria_model == logical_model
        assert selected.api_model == api_model


def test_model_override_cannot_bypass_pack_rights(monkeypatch):
    _provider(monkeypatch, "openai")
    monkeypatch.setenv("ORIA_CODE_AGENT_MODEL_OPENAI_LIGHT_PACK", "gpt-6-astra")
    with pytest.raises(CodeProviderConfigurationError, match="indisponible pour ce pack"):
        resolve_code_model("light_pack")


def test_legacy_global_model_does_not_override_pack_policy(monkeypatch):
    _provider(monkeypatch, "openai")
    monkeypatch.setenv("ORIA_CODE_AGENT_MODEL", "gpt-6-astra")
    selected = resolve_code_model("light_pack")
    assert selected.oria_model == "luna"


def test_gemini_can_be_selected_when_openrouter_and_pack_allow_it(monkeypatch):
    _provider(monkeypatch, "openrouter")
    monkeypatch.setenv("ORIA_CODE_AGENT_MODEL_OPENROUTER_PRO_PACK", "gemini-4-argon")
    selected = resolve_code_model("pro_pack")
    assert selected.provider.value == "openrouter"
    assert selected.oria_model == "gemini-4-argon"
    assert selected.api_model == "google/gemini-4-argon"


def test_discovery_requires_explicit_server_enablement(monkeypatch):
    _provider(monkeypatch, "openai")
    monkeypatch.delenv("ORIA_DISCOVERY_ENABLED", raising=False)
    with pytest.raises(CodeProviderConfigurationError, match="Découverte"):
        resolve_code_model("discovery_pack")


def test_oria_code_plan_calls_openrouter_and_settles_openrouter_usage(monkeypatch):
    import json
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.services.oria_code_agent_service import OriaCodeAgentService
    from app.services.token_billing_service import OpenRouterTokenBillingService

    _provider(monkeypatch, "openrouter")
    monkeypatch.delenv("ORIA_CODE_AGENT_MODEL", raising=False)

    class AgentRepository:
        def __init__(self):
            self.reservation = None
            self.settlement = None
            self.plan = None

        def get_plan_by_request(self, *args):
            return None

        def reserve(self, user_id, reservation_id, amount, metadata):
            self.reservation = (amount, metadata)

        def settle(self, user_id, reservation_id, credits, api_cost_xaf, metadata):
            self.settlement = (credits, api_cost_xaf, metadata)

        def mark_uncertain(self, *args):
            raise AssertionError("Unexpected uncertain settlement")

        def create_plan(self, **kwargs):
            self.plan = {"id": str(uuid4()), **kwargs, "status": "pending_review"}
            return self.plan, True

        def get_wallet(self, user_id):
            return {"user_id": user_id, "balance_credits": 900, "reserved_credits": 0}

    class ProjectRepository:
        def get_project(self, owner, project_id):
            return {"id": project_id, "status": "active"}

    class SyncRepository:
        def get_latest_checkpoint(self, owner, project_id):
            return None

    class CreditRepository:
        def get_wallet(self, user_id):
            return SimpleNamespace(pack_id="pro_pack", is_pack_active=True)

    class FakeOpenRouter:
        def __init__(self):
            self.call = None

        def chat(self, **kwargs):
            self.call = kwargs
            plan = {
                "summary": "Plan OpenRouter.", "files": [], "delete_files": [],
                "commands": [], "notes": [],
            }
            return {
                "message": json.dumps(plan),
                "model": "anthropic/claude-sonnet-5.5",
                "response_id": "or-request-1",
                "usage": {"input_tokens": 900, "output_tokens": 120},
                "provider_usage": {"provider": "openrouter"},
                "provider_cost_usd": "0.004",
            }

    agent_repo = AgentRepository()
    client = FakeOpenRouter()
    quote = SimpleNamespace(reserved_credits=100, reserved_api_cost_xaf="5.00")
    bill = SimpleNamespace(
        credits=24, total_cost_xaf="1.20", model="anthropic/claude-sonnet-5.5",
        input_tokens=900, output_tokens=120, reasoning_tokens=0,
    )
    monkeypatch.setattr(OpenRouterTokenBillingService, "estimate_reservation", lambda **kwargs: quote)
    monkeypatch.setattr(OpenRouterTokenBillingService, "calculate", lambda result: bill)

    service = OriaCodeAgentService(
        repository=agent_repo,
        project_repository=ProjectRepository(),
        sync_repository=SyncRepository(),
        runtime_repository=object(),
        runtime_service=object(),
        project_service=object(),
        credit_repository=CreditRepository(),
        openrouter_client_factory=lambda selection: client,
        clock=lambda: datetime.now(timezone.utc),
    )
    result = service.create_plan(str(uuid4()), str(uuid4()), "Ajoute un composant", "or-plan-123456")

    assert result["billing"]["provider"] == "openrouter"
    assert result["billing"]["pack_id"] == "pro_pack"
    assert result["billing"]["model"] == "claude-sonnet-5.5"
    assert client.call["model"] == "anthropic/claude-sonnet-5.5"
    assert agent_repo.reservation[0] == 100
    assert agent_repo.reservation[1]["provider"] == "openrouter"
    assert agent_repo.reservation[1]["pack_id"] == "pro_pack"
    assert agent_repo.settlement[0] == 24
    assert agent_repo.settlement[1] == "1.20"
