"""Incremental credit authorization for ORIA plugin-agent provider calls.

The initial chat response is covered by the route's normal reservation. Before
an agent asks the provider for another response, this service extends that same
reservation atomically. It never settles individual rounds; the route settles
the aggregate provider usage once at the end.
"""
from __future__ import annotations

from uuid import uuid4
from typing import Any

from app.config.credit_costs import MAX_CHAT_INPUT_TOKENS
from app.repositories.supabase_credit_repository import (
    InsufficientCreditsForActionError,
)
from app.services.token_billing_service import (
    OpenRouterTokenBillingService,
    TokenBillingError,
    TokenBillingService,
)


class PluginBillingLimitReached(RuntimeError):
    """A further provider request cannot be funded by the active pack."""

    def __init__(self, reason: str = "credits") -> None:
        self.reason = reason if reason in {"credits", "api_budget"} else "credits"
        super().__init__(self.reason)


class OriaPluginBillingExtension:
    """Extend one active reservation before every subsequent agent request."""

    def __init__(
        self,
        *,
        repository: Any,
        user_id: str,
        reservation_id: str,
        provider: str,
        model: str,
        max_output_tokens: int,
        initial_reserved_credits: int,
        web_enabled: bool = False,
    ) -> None:
        if provider not in {"openai", "openrouter"}:
            raise ValueError("Fournisseur de facturation Plugins invalide.")
        if not reservation_id:
            raise ValueError("Réservation initiale obligatoire pour ORIA Plugins.")
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int):
            raise ValueError("Plafond de sortie IA invalide.")
        self.repository = repository
        self.user_id = str(user_id)
        self.reservation_id = str(reservation_id)
        self.provider = provider
        self.model = str(model)
        if isinstance(initial_reserved_credits, bool) or not isinstance(initial_reserved_credits, int) or initial_reserved_credits <= 0:
            raise ValueError("Réservation initiale de crédits invalide.")
        self.max_output_tokens = max_output_tokens
        self.initial_reserved_credits = initial_reserved_credits
        self.total_reserved_credits = initial_reserved_credits
        self.web_enabled = bool(web_enabled)
        self.interrupted_reason: str | None = None
        self.extensions_count = 0
        self.completed_actions: list[tuple[str, str]] = []

    def record_tool_result(self, tool_name: str, result: Any) -> None:
        """Keep a concise, non-sensitive trace for a graceful stop message."""
        # Keep every completed step visible when a long tool run is stopped.
        if len(self.completed_actions) >= 20:
            return
        name = " ".join(str(tool_name or "plugin").replace("_", " ").split())[:70]
        if isinstance(result, dict) and result.get("success") is True:
            status = "résultat obtenu"
        elif isinstance(result, dict) and result.get("success") is False:
            status = "action non aboutie"
        else:
            status = "résultat reçu"
        self.completed_actions.append((name, status))

    def _completed_actions_text(self) -> str:
        if not self.completed_actions:
            return (
                "\n\nAucune action de plugin n'a été confirmée avant cet arrêt."
            )
        lines = [
            f"- {name} : {status}"
            for name, status in self.completed_actions
        ]
        return "\n\nÉtapes traitées avant l'arrêt :\n" + "\n".join(lines)

    @property
    def interrupted(self) -> bool:
        return self.interrupted_reason is not None

    @property
    def stop_message(self) -> str:
        if self.interrupted_reason == "api_budget":
            return (
                "J'ai pu effectuer une partie de votre demande, mais je me suis "
                "arrêté car le budget d'utilisation de l'IA associé à votre pack "
                "ne permet plus de réserver le prochain appel. Vous trouverez "
                "ci-dessous les étapes déjà traitées. Vous pourrez me demander "
                "de poursuivre après le renouvellement ou le changement de pack."
                + self._completed_actions_text()
            )
        if self.interrupted_reason == "tool_limit":
            return (
                "J'ai atteint la limite de sécurité des actions de plugins pour "
                "ce message. Voici les étapes déjà traitées. Vous pouvez me "
                "demander de poursuivre avec un nouveau message en précisant "
                "l'étape restante."
                + self._completed_actions_text()
            )
        return (
            "J'ai pu effectuer une partie de votre demande, mais je me suis "
            "arrêté car votre solde ne permet plus de réserver les crédits "
            "nécessaires au prochain appel IA. Voici les étapes déjà traitées. "
            "Rechargez votre pack puis envoyez-moi la suite de votre demande "
            "pour continuer."
            + self._completed_actions_text()
        )

    def mark_interrupted(self, reason: str = "credits") -> None:
        if self.interrupted_reason is None:
            self.interrupted_reason = (
                reason if reason in {"credits", "api_budget", "tool_limit"} else "credits"
            )

    def reserve_next_call(self, *, estimated_input_tokens: int) -> None:
        """Reserve the next provider round before it is sent.

        Provider input is conservatively estimated from the full continuation
        context, including previous tool results. The reservation includes the
        configured output ceiling and Web budget for that next provider call.
        """
        if self.interrupted:
            raise PluginBillingLimitReached(self.interrupted_reason or "credits")
        if (isinstance(estimated_input_tokens, bool)
                or not isinstance(estimated_input_tokens, int)
                or estimated_input_tokens <= 0):
            raise TokenBillingError("Estimation d'entrée IA invalide.")
        estimated_input_tokens = min(estimated_input_tokens, MAX_CHAT_INPUT_TOKENS)

        if self.provider == "openrouter":
            quote = OpenRouterTokenBillingService.estimate_reservation(
                provider_model=self.model,
                estimated_input_tokens=estimated_input_tokens,
                max_output_tokens=self.max_output_tokens,
                web_enabled=self.web_enabled,
            )
            amount = quote.reserved_credits
            api_cost_xaf = quote.reserved_api_cost_xaf
        else:
            amount, api_cost_xaf = TokenBillingService.estimate_reservation(
                model=self.model,
                estimated_input_tokens=estimated_input_tokens,
                max_output_tokens=self.max_output_tokens,
                web_enabled=self.web_enabled,
                include_api_cost=True,
            )

        try:
            self.repository.extend_credit_reservation(
                user_id=self.user_id,
                reference_id=self.reservation_id,
                extension_id=str(uuid4()),
                amount=int(amount),
                api_reservation_xaf=api_cost_xaf,
            )
        except InsufficientCreditsForActionError as error:
            reason = getattr(error, "reason", "credits")
            self.mark_interrupted(reason)
            raise PluginBillingLimitReached(reason) from error

        self.total_reserved_credits += int(amount)
        self.extensions_count += 1
