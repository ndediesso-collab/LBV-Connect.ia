"""Monerails REST client for ORIA TICKET.

Secrets are read only from the backend environment. Never expose this client or
its API key to the TicketingSite frontend.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Any, Mapping

import httpx


MONERAILS_API_BASE = "https://api.monerails.com/v1"
MONERAILS_COUNTRY = "GA"
MONERAILS_CURRENCY = "XAF"
MONERAILS_OPERATOR_CODES = {
    "airtel_money": "AIRTEL",
    "moov_money": "MOOV",
}


class MonerailsError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.payload = dict(payload or {})
        self.definitive = (
            status_code is not None
            and 400 <= status_code < 500
            and status_code != 408
        )


class MonerailsClient:
    """Small typed HTTP client for Monerails collections and payouts."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = MONERAILS_API_BASE,
        timeout: float = 30.0,
        http_client: httpx.Client | None = None,
    ):
        self.api_key = (api_key or os.getenv("MONERAILS_API_KEY", "")).strip()
        if not self.api_key:
            raise MonerailsError("La clé API Monerails n'est pas configurée côté serveur.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._http_client = http_client

    @staticmethod
    def _unwrap(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise MonerailsError("Réponse JSON Monerails invalide.")
        data = payload.get("data")
        if isinstance(data, dict):
            return data
        return payload

    def _request(
        self,
        method: str,
        path: str,
        *,
        idempotency_key: str | None = None,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(
            timeout=httpx.Timeout(self.timeout, connect=min(10.0, self.timeout)),
            follow_redirects=False,
        )
        try:
            response = client.request(
                method,
                f"{self.base_url}/{path.lstrip('/')}",
                headers=headers,
                params=dict(params or {}),
                json=dict(json_body or {}) if json_body is not None else None,
            )
        except httpx.TimeoutException as exc:
            raise MonerailsError(
                "Délai dépassé pendant la communication avec Monerails. "
                "Le résultat peut être incertain : ne créez pas une nouvelle opération."
            ) from exc
        except httpx.HTTPError as exc:
            raise MonerailsError(
                "Impossible de joindre l'API Monerails. Le résultat peut être incertain."
            ) from exc
        finally:
            if owns_client:
                client.close()

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        if not response.is_success:
            error = payload.get("error") if isinstance(payload, dict) else {}
            error = error if isinstance(error, dict) else {}
            message_value = error.get("message")
            if not message_value and isinstance(payload, dict):
                message_value = payload.get("message")
            message = str(message_value or f"Monerails a répondu HTTP {response.status_code}.")
            code = str(error.get("code") or error.get("type") or "") or None
            raise MonerailsError(
                message,
                status_code=response.status_code,
                code=code,
                payload=payload if isinstance(payload, dict) else {},
            )
        return self._unwrap(payload)

    @staticmethod
    def normalize_phone(phone: str) -> str:
        digits = "".join(character for character in str(phone or "") if character.isdigit())
        if digits.startswith("00"):
            digits = digits[2:]
        if digits.startswith("0") and len(digits) == 9:
            return "241" + digits[1:]
        if len(digits) == 8:
            return "241" + digits
        if digits.startswith("241") and len(digits) == 11:
            return digits
        raise MonerailsError("Le numéro Mobile Money doit être un numéro gabonais valide (+241…).")

    @staticmethod
    def operator_code(operator: str) -> str:
        try:
            return MONERAILS_OPERATOR_CODES[str(operator).strip().lower()]
        except KeyError as exc:
            raise MonerailsError("Opérateur Mobile Money non pris en charge par Monerails au Gabon.") from exc

    def list_operators(self) -> list[dict[str, Any]]:
        payload = self._request(
            "GET",
            "/operators",
            params={"currency": MONERAILS_CURRENCY, "country": MONERAILS_COUNTRY},
        )
        data = payload.get("data")
        if not isinstance(data, list):
            raise MonerailsError("Réponse de la liste des opérateurs Monerails invalide.")
        return [item for item in data if isinstance(item, dict)]

    def create_collection(
        self,
        *,
        amount: int,
        phone: str,
        customer_name: str,
        operator: str,
        client_reference: str,
        description: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        amount = int(amount)
        name = str(customer_name or "").strip()
        if amount <= 0:
            raise MonerailsError("Le montant de l'encaissement doit être positif.")
        if not 2 <= len(name) <= 80:
            raise MonerailsError("Le nom du payeur doit contenir entre 2 et 80 caractères.")
        reference = str(client_reference or "").strip()
        if not reference or len(reference) > 64:
            raise MonerailsError("Référence d'encaissement Monerails invalide.")

        body = {
            "amount": amount,
            "currency": MONERAILS_CURRENCY,
            "phone": self.normalize_phone(phone),
            "operator": self.operator_code(operator),
            "customer": {"name": name, "country": MONERAILS_COUNTRY},
            "description": str(description or "Billet ORIA TICKET")[:500],
            "client_reference": reference,
            "metadata": dict(metadata or {}),
        }
        return self._request(
            "POST",
            "/collections",
            idempotency_key=reference,
            json_body=body,
        )

    def create_payout(
        self,
        *,
        amount: int,
        recipient_name: str,
        phone: str,
        operator: str,
        client_reference: str,
        description: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        amount = int(amount)
        name = str(recipient_name or "").strip()
        if amount <= 0:
            raise MonerailsError("Le montant du payout doit être positif.")
        if not 2 <= len(name) <= 80:
            raise MonerailsError("Le nom du bénéficiaire doit contenir entre 2 et 80 caractères.")
        reference = str(client_reference or "").strip()
        if not reference or len(reference) > 64:
            raise MonerailsError("Référence de payout Monerails invalide.")

        body = {
            "amount": amount,
            "currency": MONERAILS_CURRENCY,
            "recipient": {
                "type": "mobile_money",
                "name": name,
                "phone": self.normalize_phone(phone),
                "operator": self.operator_code(operator),
                "country": MONERAILS_COUNTRY,
            },
            "description": str(description or "Reversement ORIA TICKET")[:500],
            "client_reference": reference,
            "metadata": dict(metadata or {}),
        }
        return self._request(
            "POST",
            "/payouts",
            idempotency_key=reference,
            json_body=body,
        )

    def authorize_collection(self, collection_id: str, code: str) -> dict[str, Any]:
        normalized_id = str(collection_id or "").strip()
        if not normalized_id:
            raise MonerailsError("Identifiant d'encaissement Monerails manquant.")
        payment_code = str(code or "").strip()
        if not payment_code or len(payment_code) > 32:
            raise MonerailsError("Code de validation Mobile Money invalide.")
        return self._request(
            "POST",
            f"/collections/{normalized_id}/authorize",
            idempotency_key=f"authorize_{normalized_id}_{hashlib.sha256(payment_code.encode()).hexdigest()[:16]}",
            json_body={"otp": payment_code},
        )

    def get_collection(self, collection_id: str) -> dict[str, Any]:
        return self._request("GET", f"/collections/{collection_id}")

    def get_payout(self, payout_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payouts/{payout_id}")

    @staticmethod
    def verify_webhook_signature(
        raw_body: bytes,
        signature_header: str | None,
        secret: str | None = None,
        *,
        now: float | None = None,
        tolerance_seconds: int = 300,
    ) -> bool:
        secret = (secret or os.getenv("MONERAILS_WEBHOOK_SECRET", "")).strip()
        if not secret or not raw_body or not signature_header:
            return False

        timestamp = ""
        signatures: list[str] = []
        for item in signature_header.split(","):
            if "=" not in item:
                continue
            key, value = item.strip().split("=", 1)
            if key == "t":
                timestamp = value
            elif key == "v1":
                signatures.append(value)

        if not timestamp.isdigit() or not signatures:
            return False
        current_time = time.time() if now is None else float(now)
        if abs(current_time - int(timestamp)) > tolerance_seconds:
            return False

        expected = hmac.new(
            secret.encode("utf-8"),
            timestamp.encode("ascii") + b"." + raw_body,
            hashlib.sha256,
        ).hexdigest()
        return any(hmac.compare_digest(expected, signature) for signature in signatures)
