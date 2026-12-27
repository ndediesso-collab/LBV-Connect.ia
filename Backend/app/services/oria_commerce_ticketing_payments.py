"""Payment adapter boundary for the standalone ticketing marketplace.

Manual Airtel/Moov transfers remain the only enabled adapter for the MVP.
The eBilling adapter is intentionally not implemented/enabled until merchant
credentials, callback verification and payout authorization are approved.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Protocol

from app.services.oria_commerce_service import CommerceError


class TicketingPaymentAdapter(Protocol):
    name: str

    def prepare_checkout(self, order: Mapping[str, Any]) -> dict[str, Any]:
        """Return buyer-facing payment instructions; never mark an order as paid."""


class ManualMobileMoneyAdapter:
    name = "manual_mobile_money"

    def prepare_checkout(self, order: Mapping[str, Any]) -> dict[str, Any]:
        method = str(order.get("payment_method") or "").strip()
        if method not in {"airtel_money", "moov_money"}:
            raise CommerceError(422, "Ce moyen de paiement n'est pas pris en charge.")
        recipient_key = "airtel_money_number" if method == "airtel_money" else "moov_money_number"
        recipient = str(order.get(recipient_key) or "").strip()
        if not recipient:
            raise CommerceError(503, "Le compte de collecte de cet événement n'est pas configuré.")
        custom_instructions = str(order.get("payment_instructions") or "").strip()
        return {
            "adapter": self.name,
            "mode": "manual_transfer",
            "provider": method,
            "status": "awaiting_customer_transfer",
            "recipient_number": recipient,
            "instructions": custom_instructions or (
                "Effectuez le transfert Mobile Money sur le numéro indiqué, "
                "puis déclarez le paiement. Le billet ne sera émis qu'après vérification."
            ),
            "automatic_confirmation": False,
            "issues_tickets": False,
        }


def get_ticketing_payment_adapter() -> TicketingPaymentAdapter:
    """Resolve the configured adapter and fail closed for unconfigured providers."""
    mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()
    if mode == "manual":
        return ManualMobileMoneyAdapter()
    if mode in {"ebilling", "ebilling_payin"}:
        raise CommerceError(
            503,
            "Le paiement eBilling n'est pas encore activé. "
            "Conservez le mode manuel jusqu'à la validation des accès marchands et des callbacks.",
        )
    raise CommerceError(503, "L'adaptateur de paiement configuré n'est pas disponible.")
