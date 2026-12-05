"""Ticket document delivery over email, isolated from ORIA Assistant credentials."""
from __future__ import annotations

import base64
import html
import logging
import os
from typing import Any

import requests

from app.services.oria_commerce_operations_service import OriaCommerceOperationsService
from app.services.oria_commerce_ticket_pdf import build_ticket_pdf
from app.services.oria_commerce_service import CommerceError
from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService

logger = logging.getLogger("oria.commerce.ticket_delivery")

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


def _object(value: Any) -> dict[str, Any]:
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, dict):
        raise CommerceError(503, "Réponse du service de livraison invalide.")
    return value


class OriaCommerceTicketDeliveryService:
    """Send confirmed ticket and receipt PDFs through Commerce's own Brevo credentials."""

    def __init__(
        self,
        supabase_client: Any,
        ticketing_service: OriaCommerceTicketingService | None = None,
        operations_service: OriaCommerceOperationsService | None = None,
    ):
        self.client = supabase_client
        self.ticketing_service = ticketing_service or OriaCommerceTicketingService(supabase_client)
        self.operations_service = operations_service or OriaCommerceOperationsService(supabase_client)

    def _rpc(self, name: str, params: dict[str, Any]) -> Any:
        try:
            result = self.client.rpc(name, params).execute()
            data = getattr(result, "data", None)
        except Exception as exc:
            code = str(getattr(exc, "code", ""))
            if code == "42501":
                raise CommerceError(403, "Accès refusé à cette commande ou activité.") from exc
            if code in {"P0002", "23503"}:
                raise CommerceError(404, "Commande de billetterie introuvable.") from exc
            if code in {"22023", "22001"}:
                raise CommerceError(422, "Les informations de livraison sont invalides.") from exc
            if code == "55000":
                raise CommerceError(409, "La livraison est indisponible dans l'état actuel de la commande.") from exc
            logger.exception("ORIA Commerce ticket email RPC %s failed", name)
            raise CommerceError(503, "Le service de livraison e-mail est indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse du service de livraison invalide.")
        return data

    def _finish(
        self,
        user_id: str,
        event_id: str,
        order_id: str,
        *,
        success: bool,
        error: str | None = None,
    ) -> None:
        try:
            self._rpc("oria_commerce_ticket_email_delivery_finish_v1", {
                "p_user_id": user_id,
                "p_event_id": event_id,
                "p_order_id": order_id,
                "p_success": success,
                "p_error": error[:1000] if error else None,
            })
        except Exception:
            logger.exception("Unable to finalize ORIA Commerce email delivery (order_id=%s)", order_id)

    @staticmethod
    def _attachment(name: str, payload: bytes) -> dict[str, str]:
        return {
            "name": name,
            "content": base64.b64encode(payload).decode("ascii"),
        }

    def send_paid_order_email(
        self,
        user_id: str,
        event_id: str,
        order_id: str,
    ) -> dict[str, Any]:
        api_key = os.getenv("ORIA_COMMERCE_BREVO_API_KEY", "").strip()
        sender_email = os.getenv("ORIA_COMMERCE_EMAIL_FROM", "").strip()
        sender_name = os.getenv("ORIA_COMMERCE_EMAIL_FROM_NAME", "ORIA Activité").strip()
        if not api_key or not sender_email:
            return {
                "status": "not_configured",
                "detail": "Configure ORIA_COMMERCE_BREVO_API_KEY et ORIA_COMMERCE_EMAIL_FROM pour activer les e-mails Commerce.",
            }

        claim = _object(self._rpc("oria_commerce_ticket_email_delivery_claim_v1", {
            "p_user_id": user_id,
            "p_event_id": event_id,
            "p_order_id": order_id,
        }))
        claim_status = str(claim.get("status") or "")
        if claim_status != "claimed":
            details = {
                "already_sent": "Les documents ont déjà été envoyés par e-mail.",
                "already_sending": "L'envoi e-mail de cette commande est déjà en cours.",
                "no_recipient": "Aucune adresse e-mail n'a été fournie pour cette commande.",
            }
            return {"status": claim_status or "failed", "detail": details.get(claim_status, "Livraison non disponible.")}

        try:
            payload = self.ticketing_service.get_order_for_manager(user_id, event_id, order_id)
            order = payload.get("order") if isinstance(payload, dict) else None
            if not isinstance(order, dict) or order.get("payment_status") != "paid":
                raise CommerceError(409, "Les billets ne sont disponibles qu'après validation du paiement.")
            ticket_pdf, ticket_filename = build_ticket_pdf(payload)
            if not ticket_pdf.startswith(b"%PDF-"):
                raise ValueError("Le générateur de billets n'a pas produit un PDF valide.")

            attachments = [self._attachment(ticket_filename, ticket_pdf)]
            operation_id = claim.get("operation_id")
            payment_id = claim.get("payment_id")
            business_id = claim.get("business_id")
            receipt_attached = False
            if operation_id and payment_id and business_id:
                documents = self.operations_service.list_documents(user_id, str(business_id), str(operation_id))
                receipt = next(
                    (
                        item for item in documents
                        if item.get("document_type") == "receipt"
                        and str(item.get("payment_id") or "") == str(payment_id)
                        and item.get("status") != "revoked"
                    ),
                    None,
                )
                if receipt and receipt.get("id"):
                    receipt_pdf, receipt_name = self.operations_service.get_document_pdf(
                        user_id, str(business_id), str(receipt["id"])
                    )
                    attachments.append(self._attachment(receipt_name + ".pdf", receipt_pdf))
                    receipt_attached = True

            buyer_name = html.escape(str(claim.get("buyer_name") or "client"))
            event_title = html.escape(str(claim.get("event_title") or "votre événement"))
            reference = html.escape(str(claim.get("order_reference") or ""))
            venue = html.escape(str(claim.get("event_venue") or ""))
            total = int(claim.get("total_amount") or 0)
            currency = html.escape(str(claim.get("currency") or ""))
            receipt_line = (
                "<p>Le reçu du paiement est joint à ce message.</p>"
                if receipt_attached
                else "<p>Le reçu reste consultable depuis votre lien sécurisé de commande ou auprès de l'organisateur.</p>"
            )
            message = {
                "sender": {"name": sender_name or "ORIA Activité", "email": sender_email},
                "to": [{
                    "email": str(claim["recipient_email"]),
                    "name": str(claim.get("buyer_name") or "Client"),
                }],
                "subject": f"Vos billets — {str(claim.get('event_title') or 'Événement')}",
                "htmlContent": (
                    f"<p>Bonjour {buyer_name},</p>"
                    f"<p>Votre paiement pour <strong>{event_title}</strong> est confirmé.</p>"
                    f"<p>Commande : <strong>{reference}</strong><br>"
                    f"Lieu : {venue}<br>"
                    f"Montant réglé : <strong>{total:,} {currency}</strong></p>"
                    f"<p>Vos billets électroniques avec QR codes sont joints à ce message.</p>"
                    f"{receipt_line}"
                    "<p>Présentez chaque QR code à l'entrée. Chaque billet ne peut être utilisé qu'une seule fois.</p>"
                    "<p>ORIA Activité</p>"
                ).replace(",", " "),
                "attachment": attachments,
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
                    response_detail = response.json()
                except ValueError:
                    response_detail = response.text
                raise RuntimeError(f"Brevo a refusé l'envoi ({response.status_code}): {str(response_detail)[:700]}")

            self._finish(user_id, event_id, order_id, success=True)
            return {
                "status": "sent",
                "recipient": claim["recipient_email"],
                "attachments": ["tickets.pdf", *([] if not receipt_attached else ["receipt.pdf"])],
            }
        except Exception as exc:
            logger.exception("ORIA Commerce ticket email failed (order_id=%s)", order_id)
            self._finish(user_id, event_id, order_id, success=False, error=str(exc))
            return {
                "status": "failed",
                "detail": "L'e-mail n'a pas pu être envoyé. La commande et les billets restent bien confirmés ; tu peux relancer l'envoi.",
            }
