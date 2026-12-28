"""Small, fail-closed MarzPay REST client for the Gabon ticketing marketplace.

This module only handles the provider transport. Order state, ticket issuance,
wallet allocation and payout reservations remain owned by the ticketing backend.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Any, Mapping
from uuid import UUID

import httpx


class MarzPayError(RuntimeError):
    """A provider/configuration failure with explicit finality information."""

    def __init__(self, message: str, *, definitive: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.definitive = definitive
        self.status_code = status_code


class MarzPayClient:
    BASE_URL = "https://wallet.wearemarz.com/api/v1"
    COUNTRY = "GA"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        webhook_secret: str | None = None,
        base_url: str | None = None,
        timeout: float = 15.0,
        payout_enabled: bool | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("MARZPAY_API_KEY", "")).strip()
        self.api_secret = (api_secret if api_secret is not None else os.getenv("MARZPAY_API_SECRET", "")).strip()
        self.webhook_secret = (
            webhook_secret if webhook_secret is not None else os.getenv("MARZPAY_WEBHOOK_SECRET", "")
        ).strip()
        self.base_url = (base_url or os.getenv("MARZPAY_API_BASE_URL", self.BASE_URL)).rstrip("/")
        self.timeout = timeout
        configured_payouts = os.getenv("MARZPAY_PAYOUT_ENABLED", "false").strip().lower() == "true"
        self.payout_enabled = configured_payouts if payout_enabled is None else payout_enabled
        self.transport = transport

    def _auth(self) -> tuple[str, str]:
        if not self.api_key or not self.api_secret:
            raise MarzPayError("Les identifiants API MarzPay ne sont pas configurés côté serveur.")
        return self.api_key, self.api_secret

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        auth = self._auth()
        try:
            with httpx.Client(
                base_url=self.base_url,
                auth=auth,
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                response = client.request(method, path, params=params, json=json_body)
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise MarzPayError("MarzPay a renvoyé une réponse illisible.") from exc
                if response.is_error:
                    message = payload.get("message") if isinstance(payload, dict) else None
                    raise MarzPayError(
                        f"MarzPay a refusé la requête ({response.status_code})"
                        + (f" : {message}" if message else "."),
                        definitive=400 <= response.status_code < 500,
                        status_code=response.status_code,
                    )
        except httpx.TimeoutException as exc:
            raise MarzPayError("Délai de réponse MarzPay dépassé ; vérifier le statut avant toute nouvelle tentative.") from exc
        except httpx.HTTPError as exc:
            raise MarzPayError("Impossible de joindre MarzPay.") from exc

        if not isinstance(payload, dict) or payload.get("status") != "success":
            message = payload.get("message") if isinstance(payload, dict) else None
            raise MarzPayError(str(message or "Réponse MarzPay non valide."), definitive=True)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _validate_reference(reference: str) -> str:
        try:
            parsed = UUID(str(reference))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError("La référence MarzPay doit être un UUID v4 unique.") from exc
        if parsed.version != 4:
            raise MarzPayError("La référence MarzPay doit être un UUID v4 unique.")
        return str(parsed)

    @staticmethod
    def _validate_gabon_phone(phone_number: str) -> str:
        phone = str(phone_number or "").strip()
        if not re.fullmatch(r"\+241[0-9]{8}", phone):
            raise MarzPayError("MarzPay Gabon prend actuellement en charge les numéros Airtel au format +241XXXXXXXX.")
        return phone

    def quote_collection_charge(self, amount: int, phone_number: str) -> dict[str, Any]:
        """Preview the exact fee MarzPay will apply; this call does not move money."""
        if isinstance(amount, bool) or int(amount) <= 0:
            raise MarzPayError("Le montant à encaisser doit être supérieur à zéro.")
        phone = self._validate_gabon_phone(phone_number)
        return self._request(
            "GET",
            "/collect-money/charges",
            params={"amount": int(amount), "country": self.COUNTRY, "phone_number": phone},
        )


    def collection_total_for_net(self, required_net_amount: int, phone_number: str) -> dict[str, Any]:
        """Gross up the buyer checkout so the merchant wallet nets the ticket subtotal.

        MarzPay defines collection net_amount as amount minus charge. The quote
        endpoint is authoritative, so iterate its returned charge instead of
        hard-coding a public percentage or rounding rule.
        """
        if isinstance(required_net_amount, bool) or int(required_net_amount) <= 0:
            raise MarzPayError("Le prix des billets doit être supérieur à zéro.")
        gross_amount = int(required_net_amount)
        for _ in range(8):
            quote = self.quote_collection_charge(gross_amount, phone_number)
            charge = quote.get("charge")
            charge_raw = charge.get("raw") if isinstance(charge, dict) else None
            if charge_raw is None:
                raise MarzPayError("Le devis MarzPay ne contient pas le montant des frais.")
            next_gross = int(required_net_amount) + int(charge_raw)
            if next_gross == gross_amount:
                return {
                    "ticket_amount": int(required_net_amount),
                    "checkout_amount": gross_amount,
                    "customer_fee_amount": gross_amount - int(required_net_amount),
                    "provider_fee_quote": int(charge_raw),
                    "quote": quote,
                }
            gross_amount = next_gross
        raise MarzPayError("Impossible de stabiliser le devis de frais MarzPay.")

    def start_collection(
        self,
        *,
        amount: int,
        phone_number: str,
        reference: str,
        description: str,
        callback_url: str,
        metadata: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Start a Gabon collection. A successful API response is only 'processing'."""
        if isinstance(amount, bool) or int(amount) <= 0:
            raise MarzPayError("Le montant à encaisser doit être supérieur à zéro.")
        phone = self._validate_gabon_phone(phone_number)
        unique_reference = self._validate_reference(reference)
        body: dict[str, Any] = {
            "amount": int(amount),
            "phone_number": phone,
            "country": self.COUNTRY,
            "reference": unique_reference,
            "description": str(description or "Billetterie").strip()[:255],
            "callback_url": str(callback_url).strip(),
        }
        if metadata:
            if len(metadata) > 10:
                raise MarzPayError("MarzPay accepte au maximum 10 champs de métadonnées.")
            body["metadata"] = metadata
        data = self._request("POST", "/collect-money", json_body=body)
        transaction = data.get("transaction") if isinstance(data.get("transaction"), dict) else {}
        echoed_reference = str(transaction.get("reference") or "")
        if echoed_reference and echoed_reference != unique_reference:
            raise MarzPayError("La référence de transaction renvoyée par MarzPay ne correspond pas à la commande.")
        return data

    def quote_send_money_charge(self, amount: int, phone_number: str) -> dict[str, Any]:
        """Preview the withdrawal fee before reserving an organizer's wallet balance."""
        if not self.payout_enabled:
            raise MarzPayError("Les décaissements MarzPay ne sont pas activés sur ce serveur.")
        if isinstance(amount, bool) or int(amount) <= 0:
            raise MarzPayError("Le montant du retrait doit être supérieur à zéro.")
        phone = self._validate_gabon_phone(phone_number)
        return self._request(
            "GET",
            "/send-money/charges",
            params={"amount": int(amount), "country": self.COUNTRY, "phone_number": phone},
        )

    def send_money(
        self,
        *,
        amount: int,
        phone_number: str,
        reference: str,
        description: str,
        callback_url: str,
        metadata: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Initiate a PAYOUT only when the product is explicitly enabled by operations."""
        if not self.payout_enabled:
            raise MarzPayError("Les décaissements MarzPay sont verrouillés : activer MARZPAY_PAYOUT_ENABLED après validation du compte.")
        if isinstance(amount, bool) or int(amount) <= 0:
            raise MarzPayError("Le montant du retrait doit être supérieur à zéro.")
        phone = self._validate_gabon_phone(phone_number)
        unique_reference = self._validate_reference(reference)
        body: dict[str, Any] = {
            "amount": int(amount),
            "phone_number": phone,
            "country": self.COUNTRY,
            "reference": unique_reference,
            "description": str(description or "Reversement organisateur").strip()[:255],
            "callback_url": str(callback_url).strip(),
        }
        if metadata:
            import json

            if len(metadata) > 10:
                raise MarzPayError("MarzPay accepte au maximum 10 champs de métadonnées.")
            body["metadata"] = json.dumps(metadata, separators=(",", ":"))
        data = self._request("POST", "/send-money", json_body=body)
        transaction = data.get("transaction") if isinstance(data.get("transaction"), dict) else {}
        echoed_reference = str(transaction.get("reference") or "")
        if echoed_reference and echoed_reference != unique_reference:
            raise MarzPayError("La référence du décaissement renvoyée par MarzPay ne correspond pas à la demande.")
        return data

    def get_transaction(self, transaction_uuid: str) -> dict[str, Any]:
        try:
            parsed = UUID(str(transaction_uuid))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError("Identifiant de transaction MarzPay invalide.") from exc
        return self._request("GET", f"/transactions/{parsed}")

    def get_disbursement(self, transaction_uuid: str) -> dict[str, Any]:
        try:
            parsed = UUID(str(transaction_uuid))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError("Identifiant de décaissement MarzPay invalide.") from exc
        return self._request("GET", f"/send-money/{parsed}")

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        timestamp: str | None,
        signature_header: str | None,
    ) -> bool:
        """Verify X-MarzPay-Signature over '<timestamp>.<raw body>' in constant time."""
        if not self.webhook_secret or not timestamp or not signature_header:
            return False
        match = re.search(r"(?:^|,)\s*v1=([0-9a-fA-F]{64})(?:,|$)", signature_header.strip())
        if not match:
            return False
        signed_payload = timestamp.encode("utf-8") + b"." + raw_body
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, match.group(1).lower())
