"""Shared Chat/Oria Code model rights; the backend remains the source of truth."""
from __future__ import annotations

from app.config.credit_costs import (
    OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK,
)
from app.services.chat_provider_router import ChatProvider

# Keep these mappings identical to the canonical Chat route catalog. The AI
# router imports this module too, so there is only one source of truth.
MODEL_OPENAI_IDS: dict[str, str] = {
    "luna": "gpt-6-luna",
    "gpt-5": "gpt-5",
    "gpt-5.6-terra": "gpt-5.6-terra",
    "gpt-6-sol": "gpt-6-sol",
    "gpt-6-astra": "gpt-6-astra",
}

PACK_ALLOWED_MODELS: dict[str, frozenset[str]] = {
    "light_pack": frozenset({"luna"}),
    "intermediate_pack": frozenset({"luna", "gpt-5"}),
    "pro_pack": frozenset({"luna", "gpt-5.6-terra", "gpt-6-sol"}),
    "business_pack": frozenset({"gpt-5.6-terra", "gpt-6-sol", "gpt-6-astra"}),
    "discovery_pack": frozenset({"luna"}),
}


def discovery_chat_rights(provider: ChatProvider):
    """Return the same pack rights already enforced by Oria Chat."""
    if provider is ChatProvider.OPENAI:
        return PACK_ALLOWED_MODELS
    return OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK
