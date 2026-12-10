"""Provider-aware model selection for the Oria Code developer agent.

Oria selects the model from the active provider and the authenticated user's
active pack. OpenCode is deliberately not involved in provider/model selection.
"""
from __future__ import annotations

import os
from typing import Mapping

from app.config.credit_costs import OPENROUTER_CHAT_MODEL_IDS
from app.config.chat_model_catalog import MODEL_OPENAI_IDS, discovery_chat_rights
from app.services.chat_provider_router import (
    ChatProvider,
    ChatProviderConfigurationError,
    ChatModelNotAvailableError,
    ChatProviderSelection,
    active_chat_provider,
    select_chat_model,
)


class CodeProviderConfigurationError(RuntimeError):
    """Oria Code cannot resolve a provider/model under the active pack."""


# Initial server-side policy, using only model IDs already present in the Chat
# allowlists. Administrators may override by provider+pack environment key.
_DEFAULT_CODE_MODELS: dict[ChatProvider, dict[str, str]] = {
    ChatProvider.OPENAI: {
        "light_pack": "luna",
        "intermediate_pack": "gpt-5",
        "pro_pack": "gpt-5.6-terra",
        "business_pack": "gpt-6-astra",
        "discovery_pack": "luna",
    },
    ChatProvider.OPENROUTER: {
        "light_pack": "claude-haiku-5.5",
        "intermediate_pack": "gpt-5",
        "pro_pack": "claude-sonnet-5.5",
        "business_pack": "claude-opus-5.5",
        "discovery_pack": "claude-haiku-5.5",
    },
}


def _configured_model(provider: ChatProvider, pack_id: str) -> str:
    provider_key = provider.value.upper()
    pack_key = pack_id.upper()
    specific = os.getenv(f"ORIA_CODE_AGENT_MODEL_{provider_key}_{pack_key}", "").strip()
    # Deliberately ignore the old global ORIA_CODE_AGENT_MODEL variable:
    # a global value would erase the pack-specific agent policy.
    chosen = specific or _DEFAULT_CODE_MODELS.get(provider, {}).get(pack_id, "")
    if chosen.lower() == "gpt-6-luna":
        chosen = "luna"
    return chosen.strip().lower()


def resolve_code_model(pack_id: str) -> ChatProviderSelection:
    """Freeze one model decision for the whole Oria Code planning request."""
    pack = str(pack_id or "").strip()
    try:
        provider = active_chat_provider()
        if pack == "discovery_pack" and os.getenv("ORIA_DISCOVERY_ENABLED", "0").strip() != "1":
            raise CodeProviderConfigurationError("Le Pass Découverte n'est pas activé pour Oria Code.")
        model = _configured_model(provider, pack)
        if not model:
            raise CodeProviderConfigurationError("Aucun agent Oria Code n'est configuré pour ce pack.")
        # Freeze the provider read once. Do not let a concurrent environment
        # change route this request to a different provider midway through.
        fixed_switches = (
            {"ORIA_OPENAI_ENABLED": "1", "ORIA_OPENROUTER_ENABLED": "0"}
            if provider is ChatProvider.OPENAI
            else {"ORIA_OPENAI_ENABLED": "0", "ORIA_OPENROUTER_ENABLED": "1"}
        )
        return select_chat_model(
            oria_model=model,
            pack_id=pack,
            allowed_models_by_pack=discovery_chat_rights(provider),
            openai_model_ids=MODEL_OPENAI_IDS,
            openrouter_model_ids=OPENROUTER_CHAT_MODEL_IDS,
            environ=fixed_switches,
        )
    except (ChatProviderConfigurationError, ChatModelNotAvailableError) as exc:
        raise CodeProviderConfigurationError(str(exc)) from exc


def make_openrouter_client(selection: ChatProviderSelection):
    """Create the strict Oria Code OpenRouter adapter for one selected model.

    Coding plans need plain JSON text only: no Web Search, images or Plugins.
    """
    if selection.provider is not ChatProvider.OPENROUTER:
        raise CodeProviderConfigurationError("Le client OpenRouter ne correspond pas au fournisseur sélectionné.")
    from app.services.openrouter_chat_service import OpenRouterChatService

    if selection.oria_model == "gpt-6-astra" or selection.oria_model.startswith("claude-"):
        efforts = {"fast": "low", "balanced": "medium", "deep": "high"}
    else:
        # Match the existing Oria Chat capability policy for Gemini and
        # other models that do not advertise a low-effort reasoning mode.
        efforts = {"fast": None, "balanced": "medium", "deep": "high"}
    capabilities: Mapping[str, Mapping[str, object]] = {
        selection.api_model: {
            "reasoning_efforts": efforts,
            "web_search": False,
            "images": False,
            "tool_calling": False,
        }
    }
    return OpenRouterChatService(capabilities_by_model=capabilities)
