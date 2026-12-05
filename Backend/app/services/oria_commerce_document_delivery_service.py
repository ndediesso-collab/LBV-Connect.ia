"""Universal ORIA Activity receipt email delivery with an isolated Commerce Brevo account."""
from __future__ import annotations

import base64
import html
import logging
import os
from typing import Any

import requests

from app.services.oria_commerce_operations_service import OriaCommerceOperationsService
from app.services.oria_commerce_service import CommerceError

logger = logging.getLogger("oria.commerce.document_delivery")
BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


class OriaCommerceDocumentDeliveryService:
    def __init__(
        self,
        supabase_client: Any,
        operations_service: OriaCommerceOperationsService | None = None,
    ):
        self.client = supabase_client
        self.operations_service = operations_service or OriaCommerceOperationsService(supabase_client)

    def _rpc(self, name: str, params: dict[str, Any]) -> Any:
        try:
            response = self.client.rpc(name, params).execute()
            data = getattr(response, "data", None)
        except Exception as exc:
            code = str(getattr(exc, "code", ""))
            if code == "42501":
                raise CommerceError(403, "Accès refusé à cette activité ou à ce document.") from exc
            if code in {"P0002", "23503"}:
                raise CommerceError(404, "Reçu commercial introuvable.") from exc
            if code in {"22023", "22001"}:
                raise CommerceError(422, "Adresse e-mail ou données de livraison invalides.") from exc
            if code == "55000":
                raise CommerceError(409, "Seuls les reçus de paiements confirmés peuvent être envoyés.") from exc
            logger.exception("ORIA Commerce document email RPC %s failed", name)
            raise CommerceError(503, "Le service de livraison des reçus est indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse du service de livraison des reçus invalide.")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            raise CommerceError(503, "Réponse du service de livraison des reçus invalide.")
        return data

    def _finish(
        self,
        user_id: str,
        business_id: str,
        document_id: str,
        *,
        success: bool,
        error: str | None = None,
    ) -> None:
        try:
            self._rpc("oria_commerce_document_email_delivery_finish_v1", {
                "p_user_id": user_id,
                "p_business_id": business_id,
                "p_document_id": document_id,
                "p_success": success,
                "p_error": error[:1000] if error else None,
            })
        except Exception:
            logger.exception("Unable to finalize ORIA receipt email delivery (document_id=%s)", document_id)

    def send_receipt_email(
        self,
        user_id: str,
        business_id: str,
        document_id: str,
        recipient_email: str | None = None,
    ) -> dict[str, Any]:
        api_key = os.getenv("ORIA_COMMERCE_BREVO_API_KEY", "").strip()
        sender_email = os.getenv("ORIA_COMMERCE_EMAIL_FROM", "").strip()
        sender_name = os.getenv("ORIA_COMMERCE_EMAIL_FROM_NAME", "ORIA Activité").strip()
        if not api_key or not sender_email:
            return {
                "status": "not_configured",
                "detail": "Configure ORIA_COMMERCE_BREVO_API_KEY et ORIA_COMMERCE_EMAIL_FROM pour activer les e-mails Commerce.",
            }

        claim = self._rpc("oria_commerce_document_email_delivery_claim_v1", {
            "p_user_id": user_id,
            "p_business_id": business_id,
            "p_document_id": document_id,
            "p_recipient_email": (recipient_email or "").strip() or None,
        })
        claim_status = str(claim.get("status") or "")
        if claim_status != "claimed":
            details = {
                "no_recipient": "Aucune adresse e-mail n'est enregistrée pour ce client. Ajoute son e-mail dans sa fiche ou indique une adresse.",
                "already_sent": "Ce reçu a déjà été envoyé par e-mail.",
                "already_sending": "L'envoi de ce reçu est déjà en cours.",
            }
            return {
                "status": claim_status or "failed",
                "detail": details.get(claim_status, "Livraison du reçu non disponible."),
                "recipient": claim.get("recipient_email"),
            }

        try:
            pdf, filename = self.operations_service.get_document_pdf(
                user_id, business_id, document_id
            )
            if not pdf.startswith(b"%PDF-"):
                raise ValueError("Le générateur de reçus n'a pas produit un PDF valide.")

            business_name = html.escape(str(claim.get("business_name") or "ORIA Activité"))
            customer_name = html.escape(str(claim.get("customer_name") or "client"))
            document_number = html.escape(str(claim.get("document_number") or filename))
            operation_reference = html.escape(str(claim.get("operation_reference") or ""))
            operation_title = html.escape(str(claim.get("operation_title") or ""))
            amount = int(claim.get("document_amount") or 0)
            currency = html.escape(str(claim.get("currency") or ""))
            payment_method = html.escape(str(claim.get("payment_method") or "").replace("_", " ").title())
            payment_reference = html.escape(str(claim.get("payment_reference") or ""))
            payment_reference_line = (
                f"<br>Référence : {payment_reference}" if payment_reference else ""
            )
            message = {
                "sender": {
                    "name": sender_name or "ORIA Activité",
                    "email": sender_email,
                },
                "to": [{
                    "email": str(claim["recipient_email"]),
                    "name": str(claim.get("customer_name") or "Client"),
                }],
                "subject": f"Votre reçu de paiement {str(claim.get('document_number') or '')}",
                "htmlContent": (
                    f"<p>Bonjour {customer_name},</p>"
                    f"<p>Votre paiement auprès de <strong>{business_name}</strong> a bien été confirmé.</p>"
                    f"<p>Reçu : <strong>{document_number}</strong><br>"
                    f"Opération : {operation_reference} — {operation_title}<br>"
                    f"Moyen de paiement : {payment_method}{payment_reference_line}<br>"
                    f"Montant encaissé : <strong>{amount:,} {currency}</strong></p>"
                    "<p>Vous trouverez votre reçu commercial en pièce jointe.</p>"
                    "<p>Ce reçu confirme le versement indiqué. Il ne remplace pas une facture fiscale.</p>"
                    f"<p>{business_name}<br>Document délivré par ORIA Activité</p>"
                ).replace(",", " "),
                "attachment": [{
                    "name": f"{filename}.pdf",
                    "content": base64.b64encode(pdf).decode("ascii"),
                }],
            }
            response = requests.post(
                BREVO_EMAIL_URL,
                headers={
                    "accept": "application/json",
                    "api-key": api_key,
                    "content-type": "application/json",
                },
                json=message,
                timeout=20,
            )
            if response.status_code not in {200, 201, 202}:
                try:
                    detail = response.json()
                except ValueError:
                    detail = response.text
                raise RuntimeError(
                    f"Brevo a refusé l'envoi ({response.status_code}): {str(detail)[:700]}"
                )

            self._finish(
                user_id, business_id, document_id,
                success=True,
            )
            return {
                "status": "sent",
                "recipient": claim["recipient_email"],
                "document_number": claim.get("document_number"),
            }
        except Exception as exc:
            logger.exception("ORIA Commerce receipt email failed (document_id=%s)", document_id)
            self._finish(
                user_id, business_id, document_id,
                success=False,
                error=str(exc),
            )
            return {
                "status": "failed",
                "detail": "Le reçu est enregistré, mais son e-mail n'a pas pu être envoyé. Tu peux relancer la livraison.",
            }
