"""SAFRIPAY hosted Checkout client for ORIA TICKET.

All credentials are read from backend environment variables. Never pass API
secrets from the frontend or persist them in source control.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from urllib.parse import quote, urlparse

import httpx


class SafriPayError(RuntimeError):
    """Provider/configuration error with retry finality information."""

    def __init__(
        self,
        message: str,
        *,
        definitive: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.definitive = definitive
        self.status_code = status_code


class SafriPayClient:
    BASE_URL = "https://safripay.me/api/v1"
    COUNTRY = "GA"
    PAYMENT_HOST = "safripay.me"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        webhook_secret: str | None = None,
        base_url: str | None = None,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else os.getenv("SAFRIPAY_CHECKOUT_API_KEY", "")
        ).strip()
        self.api_secret = (
            api_secret if api_secret is not None else os.getenv("SAFRIPAY_CHECKOUT_API_SECRET", "")
        ).strip()
        self.webhook_secret = (
            webhook_secret if webhook_secret is not None else os.getenv("SAFRIPAY_WEBHOOK_SECRET", "")
        ).strip()
        self.base_url = (base_url or os.getenv("SAFRIPAY_API_BASE_URL", self.BASE_URL)).rstrip("/")
        self.timeout = timeout
        self.transport = transport

    def ensure_ready(self) -> None:
        """Fail before reserving a ticket order when mandatory secrets are absent."""
        self._auth_headers()
        if not self.webhook_secret:
            raise SafriPayError(
                "Le secret webhook SAFRIPAY n'est pas configuré côté serveur.",
                definitive=True,
            )

    def _auth_headers(self) -> dict[str, str]:
        if not self.api_key or not self.api_secret:
            raise SafriPayError(
                "Les identifiants SAFRIPAY Checkout ne sont pas configurés côté serveur.",
                definitive=True,
            )
        return {
            "X-Api-Key": self.api_key,
            "X-Api-Secret": self.api_secret,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = self._auth_headers()
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers=headers,
                timeout=self.timeout,
                transport=self.transport,
                follow_redirects=False,
            ) as client:
                response = client.request(method, path, json=json_body)
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise SafriPayError("SAFRIPAY a renvoyé une réponse JSON illisible.") from exc
                if response.is_error:
                    message = payload.get("message") if isinstance(payload, dict) else None
                    raise SafriPayError(
                        f"SAFRIPAY a refusé la requête ({response.status_code})"
                        + (f" : {message}" if message else "."),
                        definitive=400 <= response.status_code < 500 and response.status_code != 408,
                        status_code=response.status_code,
                    )
        except httpx.TimeoutException as exc:
            raise SafriPayError(
                "Délai de réponse SAFRIPAY dépassé ; vérifier la commande avant toute nouvelle tentative."
            ) from exc
        except httpx.HTTPError as exc:
            raise SafriPayError("Impossible de joindre SAFRIPAY.") from exc

        if not isinstance(payload, dict) or payload.get("success") is not True:
            message = payload.get("message") if isinstance(payload, dict) else None
            raise SafriPayError(
                str(message or "Réponse SAFRIPAY non valide."),
                definitive=True,
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise SafriPayError("La réponse SAFRIPAY ne contient pas de données valides.", definitive=True)
        return data

    @staticmethod
    def _safe_payment_url(value: Any) -> str:
        url = str(value or "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in {
            SafriPayClient.PAYMENT_HOST,
            "www." + SafriPayClient.PAYMENT_HOST,
        }:
            raise SafriPayError("SAFRIPAY a renvoyé une URL de paiement non autorisée.", definitive=True)
        return url

    @staticmethod
    def amount_to_xaf(value: Any) -> int:
        """Convert SAFRIPAY decimal amount text to whole XAF without rounding."""
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise SafriPayError("Le montant communiqué par SAFRIPAY est invalide.") from exc
        if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
            raise SafriPayError("Le montant SAFRIPAY doit être un montant XAF entier.")
        return int(amount)

    @staticmethod
    def validate_client_order_id(value: str) -> str:
        value = str(value or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", value):
            raise SafriPayError("La référence interne SAFRIPAY est invalide.", definitive=True)
        return value

    def create_checkout_order(
        self,
        *,
        amount: int,
        currency: str,
        client_order_id: str,
        customer_name: str,
        customer_mobile: str,
        note: str,
        redirect_url: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(amount, bool) or int(amount) <= 0:
            raise SafriPayError("Le montant à encaisser doit être supérieur à zéro.", definitive=True)
        if currency != "XAF":
            raise SafriPayError("ORIA TICKET accepte uniquement les paiements en XAF.", definitive=True)
        reference = self.validate_client_order_id(client_order_id)
        body: dict[str, Any] = {
            "amount": int(amount),
            "currency": currency,
            "client_order_id": reference,
            "customer_name": str(customer_name or "").strip()[:160],
            "customer_mobile": str(customer_mobile or "").strip()[:24],
            "note": str(note or "Billet ORIA TICKET").strip()[:50],
        }
        if redirect_url:
            parsed = urlparse(str(redirect_url).strip())
            if parsed.scheme != "https" or not parsed.netloc:
                raise SafriPayError("L'URL de retour SAFRIPAY doit être une adresse HTTPS.", definitive=True)
            body["redirect_url"] = redirect_url

        data = self._request("POST", "/checkout/orders", json_body=body)
        echoed_reference = str(data.get("client_order_id") or reference)
        if echoed_reference != reference:
            raise SafriPayError("La référence SAFRIPAY ne correspond pas à la commande ORIA.", definitive=True)
        order_id = str(data.get("order_id") or "").strip()
        payment_url = self._safe_payment_url(data.get("payment_url"))
        if not order_id:
            raise SafriPayError("SAFRIPAY n'a pas renvoyé l'identifiant de commande.")
        return {
            **data,
            "order_id": order_id,
            "client_order_id": reference,
            "payment_url": payment_url,
        }

    def get_checkout_order(self, order_id_or_client_order_id: str) -> dict[str, Any]:
        identifier = str(order_id_or_client_order_id or "").strip()
        if not identifier or len(identifier) > 160:
            raise SafriPayError("Identifiant de commande SAFRIPAY invalide.", definitive=True)
        data = self._request("GET", "/checkout/orders/" + quote(identifier, safe=""))
        nested_order = data.get("order")
        if isinstance(nested_order, dict):
            return {**data, **nested_order}
        return data

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature_header: str | None,
        now: int | None = None,
    ) -> bool:
        """Verify X-Signature: t=<unix>,v1=<hex HMAC-SHA256>."""
        if not self.webhook_secret or not signature_header:
            return False
        parts: dict[str, str] = {}
        for item in str(signature_header).split(","):
            if "=" not in item:
                continue
            key, value = item.strip().split("=", 1)
            parts[key.strip()] = value.strip()
        timestamp = parts.get("t", "")
        signature = parts.get("v1", "")
        if not timestamp.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
            return False
        current = int(time.time()) if now is None else int(now)
        if abs(current - int(timestamp)) > 300:
            return False
        signed_payload = timestamp.encode("ascii") + b"." + raw_body
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature.lower())
