"""Private PDF delivery from ORIA Commerce to one authenticated visitor conversation."""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any
from uuid import UUID, uuid4

from app.core.supabase import supabase

logger = logging.getLogger("oria.commerce.assistant_documents")
BUCKET = "oria-commerce-assistant-documents"
MAX_PDF_BYTES = 15 * 1024 * 1024


class AssistantDocumentError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _uuid(value: object, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise AssistantDocumentError(422, f"Identifiant {label} invalide.") from exc


def _object(data: Any) -> dict[str, Any]:
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise AssistantDocumentError(503, "Réponse documentaire ORIA invalide.")
    return data


def _rpc(client: Any, name: str, params: dict[str, Any]) -> Any:
    try:
        response = client.rpc(name, params).execute()
        data = getattr(response, "data", None)
    except Exception as exc:
        code = str(getattr(exc, "code", ""))
        if code == "42501":
            raise AssistantDocumentError(403, "Accès refusé à cette demande ou à cette entreprise.") from exc
        if code == "P0002":
            raise AssistantDocumentError(404, "Demande ou document introuvable.") from exc
        if code in {"55000", "23505"}:
            raise AssistantDocumentError(409, "La validation du marchand est nécessaire ou l'opération est déjà effectuée.") from exc
        if code in {"22023", "22001", "23502", "23514"}:
            raise AssistantDocumentError(422, "Les informations du document sont invalides.") from exc
        raise AssistantDocumentError(503, "Le service de documents ORIA est temporairement indisponible.") from exc
    if data is None:
        raise AssistantDocumentError(503, "Réponse Supabase invalide pour le document.")
    return data


class OriaCommerceAssistantDocumentsService:
    def __init__(self, supabase_client: Any = supabase):
        self.client = supabase_client

    def validate_request(self, user_id: str, business_id: str, request_id: str) -> dict[str, Any]:
        return _object(_rpc(self.client, "oria_commerce_assistant_request_validate_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_request_id": _uuid(request_id, "demande"),
        }))

    def publish_pdf(
        self,
        user_id: str,
        business_id: str,
        request_id: str,
        *,
        document_type: str,
        title: str,
        file_name: str,
        pdf_bytes: bytes,
    ) -> dict[str, Any]:
        business = _uuid(business_id, "entreprise")
        request = _uuid(request_id, "demande")
        user = _uuid(user_id, "utilisateur")
        clean_title = str(title or "").strip()
        if document_type not in {"ticket", "receipt", "other"}:
            raise AssistantDocumentError(422, "Type de document invalide.")
        if not 1 <= len(clean_title) <= 160:
            raise AssistantDocumentError(422, "Le titre du document doit contenir de 1 à 160 caractères.")
        if not isinstance(pdf_bytes, bytes) or not pdf_bytes.startswith(b"%PDF-"):
            raise AssistantDocumentError(422, "Le fichier transmis n'est pas un PDF valide.")
        if len(pdf_bytes) > MAX_PDF_BYTES:
            raise AssistantDocumentError(413, "Le PDF ne peut pas dépasser 15 Mo.")

        raw_name = str(file_name or "").replace("\\", "/").split("/")[-1].strip()
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)[:180].strip("._")
        if not safe_name:
            safe_name = f"{document_type}_{request[:8]}.pdf"
        if not safe_name.lower().endswith(".pdf"):
            safe_name = (safe_name[:176] + ".pdf")[:180]

        document_id = str(uuid4())
        storage_path = f"{business}/{request}/{document_id}.pdf"
        bucket = self.client.storage.from_(BUCKET)
        try:
            bucket.upload(
                storage_path,
                pdf_bytes,
                file_options={"content-type": "application/pdf", "upsert": "false"},
            )
        except Exception as exc:
            logger.exception("ORIA assistant PDF upload failed")
            raise AssistantDocumentError(503, "Impossible de déposer le PDF dans le stockage privé.") from exc

        try:
            result = _object(_rpc(self.client, "oria_commerce_assistant_document_publish_v1", {
                "p_user_id": user,
                "p_business_id": business,
                "p_request_id": request,
                "p_document_id": document_id,
                "p_document_type": document_type,
                "p_title": clean_title,
                "p_file_name": safe_name,
                "p_storage_path": storage_path,
            }))
            return result
        except Exception:
            try:
                bucket.remove([storage_path])
            except Exception:
                logger.exception("ORIA assistant orphan PDF cleanup failed")
            raise

    def publish_ticket_order_pdf(
        self,
        user_id: str,
        event_id: str,
        order_id: str,
        ticket_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Publish the C3-generated paid ticket PDF into its originating Assistant conversation."""
        user = _uuid(user_id, "utilisateur")
        event = _uuid(event_id, "événement")
        order = _uuid(order_id, "commande")
        context = _object(_rpc(self.client, "oria_commerce_assistant_ticket_document_context_v1", {
            "p_user_id": user,
            "p_event_id": event,
            "p_order_id": order,
        }))
        existing = context.get("document")
        if isinstance(existing, dict) and existing.get("id"):
            return {"status": "already_published", "document": existing}

        order_data = ticket_payload.get("order") if isinstance(ticket_payload, dict) else None
        if not isinstance(order_data, dict) or order_data.get("payment_status") != "paid":
            raise AssistantDocumentError(409, "Le billet ne peut être publié qu'après validation effective du paiement.")
        from app.services.oria_commerce_ticket_pdf import build_ticket_pdf
        try:
            pdf_bytes, raw_file_name = build_ticket_pdf(ticket_payload)
        except (KeyError, TypeError, ValueError) as exc:
            raise AssistantDocumentError(409, "Les billets C3 ne sont pas encore disponibles pour cette commande.") from exc
        if not isinstance(pdf_bytes, bytes) or not pdf_bytes.startswith(b"%PDF-"):
            raise AssistantDocumentError(422, "Le générateur C3 n'a pas fourni un PDF valide.")
        if len(pdf_bytes) > MAX_PDF_BYTES:
            raise AssistantDocumentError(413, "Le PDF ne peut pas dépasser 15 Mo.")

        business = _uuid(context.get("business_id"), "entreprise")
        document_id = str(uuid4())
        raw_name = str(raw_file_name or "tickets.pdf").replace("\\", "/").split("/")[-1].strip()
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)[:180].strip("._") or f"tickets_{order[:8]}.pdf"
        if not safe_name.lower().endswith(".pdf"):
            safe_name = (safe_name[:176] + ".pdf")[:180]
        storage_path = f"{business}/{order}/{document_id}.pdf"
        bucket = self.client.storage.from_(BUCKET)
        try:
            bucket.upload(
                storage_path,
                pdf_bytes,
                file_options={"content-type": "application/pdf", "upsert": "false"},
            )
        except Exception as exc:
            logger.exception("ORIA assistant C3 ticket PDF upload failed")
            raise AssistantDocumentError(503, "Impossible de déposer les billets dans le stockage privé de la boutique.") from exc

        try:
            result = _object(_rpc(self.client, "oria_commerce_assistant_ticket_document_publish_v1", {
                "p_user_id": user,
                "p_event_id": event,
                "p_order_id": order,
                "p_document_id": document_id,
                "p_title": f"Billets — {str(context.get('event_title') or 'Événement')}"[:160],
                "p_file_name": safe_name,
                "p_storage_path": storage_path,
            }))
            # Concurrent retries may both upload, but only one published row is kept.
            # Remove this request's unused file if another retry won the unique order index.
            if str(result.get("id") or "") != document_id:
                try:
                    bucket.remove([storage_path])
                except Exception:
                    logger.exception("ORIA duplicate ticket PDF cleanup failed")
            return {"status": "published", "document": result}
        except Exception:
            try:
                bucket.remove([storage_path])
            except Exception:
                logger.exception("ORIA assistant ticket PDF orphan cleanup failed")
            raise

    def get_public_pdf(
        self,
        assistant_id: str,
        conversation_id: str,
        document_id: str,
        visitor_token: str,
    ) -> tuple[bytes, str]:
        if not visitor_token or len(visitor_token) < 32 or len(visitor_token) > 256:
            raise AssistantDocumentError(401, "Session visiteur invalide.")
        token_hash = hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
        metadata = _object(_rpc(self.client, "oria_commerce_assistant_document_public_get_v1", {
            "p_assistant_id": _uuid(assistant_id, "assistant"),
            "p_conversation_id": _uuid(conversation_id, "conversation"),
            "p_document_id": _uuid(document_id, "document"),
            "p_visitor_token_sha256": token_hash,
        }))
        storage_path = str(metadata.get("storage_path") or "")
        if not storage_path:
            raise AssistantDocumentError(503, "Chemin de document indisponible.")
        try:
            file_data = self.client.storage.from_(BUCKET).download(storage_path)
        except Exception as exc:
            logger.exception("ORIA assistant private PDF download failed")
            raise AssistantDocumentError(503, "Le document est momentanément indisponible.") from exc
        if not isinstance(file_data, bytes) or not file_data.startswith(b"%PDF-"):
            raise AssistantDocumentError(503, "Le fichier PDF stocké est illisible.")
        return file_data, str(metadata.get("file_name") or "document.pdf")
