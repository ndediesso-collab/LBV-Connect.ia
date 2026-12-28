"""Server-side client for MarzPay collections.

Credentials are read only from the backend environment. Never import this
module from frontend or mobile code.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from typing import Any
from uuid import UUID

import requests


MARZPAY_BASE_URL = "https://wallet.wearemarz.com/api/v1"
MARZPAY_COUNTRY = "GA"
MARZPAY_CURRENCY = "XAF"


class MarzPayError(Exception):
    def __init__(self, message: str, *, code: str = "MARZPAY_ERROR", status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class MarzPayClient:
    """Small, strict HTTP client for MarzPay's collection and transaction APIs."""

    def __init__(self) -> None:
        self.api_key = os.getenv("MARZPAY_API_KEY", "").strip()
        self.api_secret = os.getenv("MARZPAY_API_SECRET", "").strip()
        self.webhook_secret = os.getenv("MARZPAY_WEBHOOK_SECRET", "").strip()
        self.callback_url = os.getenv(
            "MARZPAY_CALLBACK_URL",
            "https://lbv-connect-api.onrender.com/public/commerce/marzpay/webhook",
        ).strip()
        try:
            self.timeout_seconds = max(5, min(int(os.getenv("MARZPAY_TIMEOUT_SECONDS", "25")), 60))
        except (TypeError, ValueError):
            self.timeout_seconds = 25

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_secret and self.webhook_secret and self.callback_url.startswith("https://"))

    def _headers(self) -> dict[str, str]:
        if not self.api_key or not self.api_secret:
            raise MarzPayError(
                "Le paiement MarzPay n'est pas encore configuré sur le serveur.",
                code="MARZPAY_NOT_CONFIGURED",
                status_code=503,
            )
        raw = f"{self.api_key}:{self.api_secret}".encode("utf-8")
        encoded = base64.b64encode(raw).decode("ascii")
        return {
            "Authorization": f"Basic {encoded}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _decode_response(response: requests.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise MarzPayError(
                "MarzPay a renvoyé une réponse illisible.",
                code="MARZPAY_INVALID_RESPONSE",
                status_code=502,
            ) from exc
        if not isinstance(payload, dict):
            raise MarzPayError(
                "MarzPay a renvoyé un format de réponse inattendu.",
                code="MARZPAY_INVALID_RESPONSE",
                status_code=502,
            )
        if response.status_code >= 400 or payload.get("status") == "error":
            error_code = str(payload.get("error_code") or "MARZPAY_REQUEST_FAILED")[:100]
            # Do not return provider payloads or credentials to the buyer.
            message = str(payload.get("message") or "MarzPay a refusé la demande.")[:300]
            status_code = 409 if error_code == "DUPLICATE_REFERENCE" else 502
            raise MarzPayError(message, code=error_code, status_code=status_code)
        return payload

    @staticmethod
    def _transaction_envelope(payload: dict[str, Any]) -> dict[str, Any]:
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        transaction = data.get("transaction") if isinstance(data, dict) else None
        if not isinstance(transaction, dict):
            transaction = payload.get("transaction")
        if not isinstance(transaction, dict):
            raise MarzPayError(
                "La réponse MarzPay ne contient aucune transaction.",
                code="MARZPAY_INVALID_RESPONSE",
                status_code=502,
            )
        return {
            "transaction": transaction,
            "collection": data.get("collection") if isinstance(data, dict) else payload.get("collection"),
            "event_type": payload.get("event_type"),
            "metadata": payload.get("metadata"),
        }

    def collect_money(
        self,
        *,
        amount: int,
        phone_number: str,
        reference: str,
        order_id: str,
        order_reference: str,
        event_title: str,
    ) -> dict[str, Any]:
        if not self.callback_url.startswith("https://"):
            raise MarzPayError(
                "L'URL de notification MarzPay doit utiliser HTTPS.",
                code="MARZPAY_CALLBACK_NOT_CONFIGURED",
                status_code=503,
            )
        try:
            reference = str(UUID(reference))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError(
                "La référence de paiement MarzPay est invalide.",
                code="MARZPAY_INVALID_REFERENCE",
                status_code=422,
            ) from exc
        if amount < 100:
            raise MarzPayError(
                "Le montant minimum de collecte MarzPay au Gabon est de 100 XAF.",
                code="MARZPAY_AMOUNT_TOO_LOW",
                status_code=422,
            )
        if not re.fullmatch(r"\+241[0-9]{8}", str(phone_number or "")):
            raise MarzPayError(
                "Le numéro Airtel du payeur doit être au format international +241.",
                code="MARZPAY_INVALID_PHONE",
                status_code=422,
            )

        payload = {
            "amount": int(amount),
            "phone_number": phone_number,
            "country": MARZPAY_COUNTRY,
            "reference": reference,
            "description": f"Billetterie ORIA - {str(event_title or 'Événement')}"[:255],
            "callback_url": self.callback_url,
            "metadata": [
                {"orderId": str(order_id)},
                {"orderReference": str(order_reference)},
                {"source": "oria_ticketing"},
            ],
        }

        try:
            response = requests.post(
                f"{MARZPAY_BASE_URL}/collect-money",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout_seconds,
            )
        except MarzPayError:
            raise
        except requests.RequestException as exc:
            # The provider may have received the request even if the client timed out.
            # Keep the same UUID reference for any safe reconciliation/retry.
            raise MarzPayError(
                "Le résultat de l'initialisation MarzPay est incertain. Vérifie le statut avant de relancer le paiement.",
                code="MARZPAY_INITIATION_UNKNOWN",
                status_code=504,
            ) from exc

        decoded = self._decode_response(response)
        envelope = self._transaction_envelope(decoded)
        transaction = envelope["transaction"]
        returned_reference = str(transaction.get("reference") or "")
        if returned_reference != reference:
            raise MarzPayError(
                "La référence retournée par MarzPay ne correspond pas à la commande.",
                code="MARZPAY_REFERENCE_MISMATCH",
                status_code=502,
            )
        return {
            **envelope,
            "mode": (
                (envelope.get("collection") or {}).get("mode")
                if isinstance(envelope.get("collection"), dict) else None
            ),
        }

    def get_transaction(self, transaction_uuid: str) -> dict[str, Any]:
        try:
            normalized_uuid = str(UUID(transaction_uuid))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError(
                "Identifiant de transaction MarzPay invalide.",
                code="MARZPAY_INVALID_TRANSACTION_ID",
                status_code=422,
            ) from exc
        try:
            response = requests.get(
                f"{MARZPAY_BASE_URL}/transactions/{normalized_uuid}",
                headers=self._headers(),
                timeout=self.timeout_seconds,
            )
        except MarzPayError:
            raise
        except requests.RequestException as exc:
            raise MarzPayError(
                "Impossible de vérifier le statut auprès de MarzPay.",
                code="MARZPAY_STATUS_UNAVAILABLE",
                status_code=502,
            ) from exc
        return self._transaction_envelope(self._decode_response(response))

    def verify_webhook(self, *, raw_body: bytes, timestamp: str, signature: str) -> bool:
        if not self.webhook_secret:
            raise MarzPayError(
                "La signature du webhook MarzPay n'est pas configurée.",
                code="MARZPAY_WEBHOOK_NOT_CONFIGURED",
                status_code=503,
            )
        timestamp = str(timestamp or "").strip()
        signature = str(signature or "").strip()
        if not timestamp or len(timestamp) > 100 or not signature:
            return False

        # MarzPay sends a composite header such as "t=...,v1=<hex>".
        # Accept both that documented form and the bare "v1=<hex>" form.
        match = re.search(r"(?:^|,)\\s*v1=([a-fA-F0-9]{64})(?:\\s*,|$)", signature)
        if not match:
            return False

        signed_payload = timestamp.encode("utf-8") + b"." + raw_body
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected.lower(), match.group(1).lower())


    def find_transaction_by_reference(self, reference: str) -> dict[str, Any] | None:
        """Reconcile an uncertain POST using MarzPay's reference filter."""
        try:
            normalized_reference = str(UUID(reference))
        except (TypeError, ValueError, AttributeError) as exc:
            raise MarzPayError(
                "Référence de transaction MarzPay invalide.",
                code="MARZPAY_INVALID_REFERENCE",
                status_code=422,
            ) from exc
        try:
            response = requests.get(
                f"{MARZPAY_BASE_URL}/transactions",
                headers=self._headers(),
                params={"reference": normalized_reference, "type": "collection", "per_page": 10, "page": 1},
                timeout=self.timeout_seconds,
            )
        except MarzPayError:
            raise
        except requests.RequestException as exc:
            raise MarzPayError(
                "Impossible de rechercher la transaction MarzPay.",
                code="MARZPAY_RECONCILIATION_UNAVAILABLE",
                status_code=502,
            ) from exc
        payload = self._decode_response(response)
        data = payload.get("data")
        rows: list[Any] = []
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            for key in ("data", "transactions", "items"):
                if isinstance(data.get(key), list):
                    rows = data[key]
                    break
        for row in rows:
            if isinstance(row, dict) and str(row.get("reference") or "") == normalized_reference:
                return self._transaction_envelope({"transaction": row, "collection": row.get("collection")})
        return None
