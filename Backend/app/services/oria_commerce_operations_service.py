"""Universal commercial operations, multi-payment ledger and receipt delivery for ORIA Activity."""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from typing import Any, Mapping
from uuid import UUID

from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from app.services.oria_commerce_service import CommerceError, OriaCommerceService

logger = logging.getLogger("oria.commerce.operations")

BUCKET = "oria-commerce-documents"
WRITE_ROLES = {"owner", "admin", "operator"}
OPERATION_TYPES = {"sale", "rental", "service", "reservation", "ticketing", "other"}
OPERATION_STATUSES = {"draft", "confirmed", "in_progress", "completed", "cancelled"}
ITEM_TYPES = {"product", "service", "rental", "ticket", "other"}
PAYMENT_METHODS = {"airtel_money", "moov_money", "cash", "bank_transfer", "card", "cheque", "other"}
PAYMENT_DIRECTIONS = {"payment", "refund"}
PAYMENT_STATES = {"pending", "submitted"}


def _uuid(value: Any, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {field} invalide.") from exc


def _rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _first(value: Any) -> dict[str, Any] | None:
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else None


def _date(value: Any, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise CommerceError(422, f"Date {field} invalide.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CommerceError(422, f"La date {field} doit inclure un fuseau horaire explicite.")
    return parsed.astimezone(timezone.utc).isoformat()


def _decimal(value: Any, field: str, *, minimum: Decimal, maximum: Decimal) -> Decimal:
    if isinstance(value, bool):
        raise CommerceError(422, f"Valeur {field} invalide.")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CommerceError(422, f"Valeur {field} invalide.") from exc
    if not parsed.is_finite() or parsed < minimum or parsed > maximum:
        raise CommerceError(422, f"Valeur {field} hors limites.")
    return parsed


def _integer(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise CommerceError(422, f"Valeur {field} invalide.")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CommerceError(422, f"Valeur {field} invalide.") from exc
    if str(value).strip() not in {str(parsed), f"{parsed}.0"}:
        raise CommerceError(422, f"Valeur {field} doit être un nombre entier.")
    if parsed < minimum or parsed > maximum:
        raise CommerceError(422, f"Valeur {field} hors limites.")
    return parsed


def _pdf_safe_text(value: Any) -> str:
    """Keep French/Western European characters while avoiding unsupported PDF glyphs."""
    raw = str(value if value is not None else "—")
    cleaned = "".join(char if char.isprintable() else " " for char in raw)
    return cleaned.encode("cp1252", errors="replace").decode("cp1252")


def build_receipt_pdf(snapshot: Mapping[str, Any]) -> bytes:
    """Render a commercial payment receipt, not a tax invoice."""
    business = snapshot.get("business") if isinstance(snapshot.get("business"), dict) else {}
    customer = snapshot.get("customer") if isinstance(snapshot.get("customer"), dict) else {}
    operation = snapshot.get("operation") if isinstance(snapshot.get("operation"), dict) else {}
    payment = snapshot.get("payment") if isinstance(snapshot.get("payment"), dict) else {}

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A5)
    width, height = A5
    pdf.setTitle(_pdf_safe_text(snapshot.get("document_number") or "Reçu ORIA"))
    pdf.setAuthor("ORIA Activité")

    margin = 34
    y = height - 42
    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(margin, y, _pdf_safe_text(business.get("name") or "ORIA ACTIVITÉ")[:70])
    y -= 18
    pdf.setFont("Helvetica", 8)
    pdf.drawString(margin, y, _pdf_safe_text("REÇU COMMERCIAL DE PAIEMENT"))
    pdf.drawRightString(width - margin, y, _pdf_safe_text(snapshot.get("document_number") or ""))
    y -= 12
    pdf.setLineWidth(0.8)
    pdf.line(margin, y, width - margin, y)
    y -= 25

    def label_value(label: str, value: Any) -> None:
        nonlocal y
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(margin, y, _pdf_safe_text(label.upper()))
        pdf.setFont("Helvetica", 9)
        pdf.drawString(margin + 105, y, _pdf_safe_text(value or "—")[:80])
        y -= 19

    label_value("Client", customer.get("display_name"))
    if customer.get("company_name"):
        label_value("Organisation", customer.get("company_name"))
    label_value("Opération", operation.get("reference"))
    label_value("Objet", operation.get("title"))
    label_value("Type", operation.get("operation_type"))
    label_value("Date", payment.get("confirmed_at"))

    y -= 3
    pdf.line(margin, y, width - margin, y)
    y -= 22
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(margin, y, _pdf_safe_text("DÉTAIL DU RÈGLEMENT"))
    y -= 22
    label_value("Moyen", str(payment.get("payment_method") or "").replace("_", " ").title())
    label_value("Référence", payment.get("payment_reference"))
    label_value("Montant reçu", f"{int(payment.get('amount') or 0):,} {payment.get('currency') or snapshot.get('currency') or ''}".replace(",", " "))
    label_value("Total opération", f"{int(operation.get('total_amount') or 0):,} {operation.get('currency') or ''}".replace(",", " "))
    label_value("Solde restant", f"{int(snapshot.get('balance_due') or 0):,} {operation.get('currency') or ''}".replace(",", " "))

    y -= 10
    pdf.line(margin, y, width - margin, y)
    y -= 20
    style = ParagraphStyle("receipt-note", fontName="Helvetica", fontSize=7.5, leading=10, textColor=colors.darkgrey)
    note = Paragraph(
        "Ce document confirme uniquement le versement indiqué ci-dessus. "
        "Il constitue un reçu commercial et ne remplace pas une facture fiscale.",
        style,
    )
    _, note_height = note.wrap(width - margin * 2, 60)
    note.drawOn(pdf, margin, y - note_height)

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


class OriaCommerceOperationsService:
    """Tenant-scoped operations and payment orchestration over private RPCs."""

    def __init__(self, supabase_client: Any, commerce_service: OriaCommerceService | None = None):
        self.client = supabase_client
        self.commerce_service = commerce_service or OriaCommerceService(supabase_client)

    def _context(self, user_id: str, business_id: str, *, write: bool = False) -> dict[str, Any]:
        context = self.commerce_service.get_context(user_id, business_id)
        member = context.get("member") if isinstance(context.get("member"), dict) else {}
        role = str(member.get("role") or context.get("role") or "")
        if not role:
            raise CommerceError(403, "Accès refusé à cette activité.")
        if write and role not in WRITE_ROLES:
            raise CommerceError(403, "Ton rôle ne permet pas de modifier les opérations de cette activité.")
        business = context.get("business") if isinstance(context.get("business"), dict) else context
        return {"role": role, "business": business}

    def _rpc(self, name: str, params: dict[str, Any]) -> Any:
        try:
            response = self.client.rpc(name, params).execute()
            data = getattr(response, "data", None)
        except Exception as exc:
            code = str(getattr(exc, "code", ""))
            if code == "42501":
                raise CommerceError(403, "Accès refusé à cette activité ou opération.") from exc
            if code in {"P0002", "23503"}:
                raise CommerceError(404, "Ressource ORIA Activité introuvable.") from exc
            if code == "23505":
                raise CommerceError(409, "Cette opération existe déjà ou entre en conflit avec les données actuelles.") from exc
            if code in {"22023", "22001", "22P02", "22003"}:
                raise CommerceError(422, "Les informations transmises sont invalides.") from exc
            if code == "55000":
                raise CommerceError(409, "Cette opération n'est pas autorisée dans l'état actuel.") from exc
            logger.exception("ORIA operations RPC %s failed", name)
            raise CommerceError(503, "Le service des opérations est temporairement indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse ORIA Activité invalide.")
        return data

    def _object_rpc(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        data = _first(self._rpc(name, params))
        if data is None:
            raise CommerceError(503, "Réponse ORIA Activité invalide.")
        return data

    @staticmethod
    def _validate_operation(fields: Mapping[str, Any], currency: str) -> dict[str, Any]:
        allowed = {
            "customer_id", "operation_type", "title", "description", "status", "source",
            "source_reference", "occurred_at", "due_at", "metadata", "items",
        }
        if set(fields) - allowed:
            raise CommerceError(422, "Certains champs de l'opération ne sont pas reconnus.")
        customer_id = _uuid(fields.get("customer_id"), "client")
        operation_type = str(fields.get("operation_type") or "").strip()
        if operation_type not in OPERATION_TYPES:
            raise CommerceError(422, "Type d'opération invalide.")
        title = str(fields.get("title") or "").strip()
        if not 1 <= len(title) <= 180:
            raise CommerceError(422, "Le titre doit contenir entre 1 et 180 caractères.")
        description = str(fields.get("description") or "").strip() or None
        if description and len(description) > 5000:
            raise CommerceError(422, "La description est trop longue.")
        status = str(fields.get("status") or "confirmed")
        if status not in OPERATION_STATUSES:
            raise CommerceError(422, "Statut d'opération invalide.")
        source = str(fields.get("source") or "manual")
        if source not in {"manual", "assistant", "ticketing"}:
            raise CommerceError(422, "Origine de l'opération invalide.")
        source_reference = str(fields.get("source_reference") or "").strip() or None
        if source_reference and len(source_reference) > 180:
            raise CommerceError(422, "La référence source est trop longue.")
        metadata = fields.get("metadata") or {}
        if not isinstance(metadata, dict) or len(metadata) > 60:
            raise CommerceError(422, "Les informations complémentaires doivent être un objet simple.")
        if len(str(metadata)) > 12000:
            raise CommerceError(422, "Les informations complémentaires sont trop volumineuses.")
        raw_items = fields.get("items")
        if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 50:
            raise CommerceError(422, "Ajoute entre 1 et 50 lignes à l'opération.")
        items: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_items):
            if not isinstance(raw, Mapping):
                raise CommerceError(422, f"La ligne {index + 1} est invalide.")
            item_allowed = {"catalog_item_id", "item_type", "name", "description", "quantity", "unit_price", "attributes"}
            if set(raw) - item_allowed:
                raise CommerceError(422, f"La ligne {index + 1} contient un champ non reconnu.")
            item_type = str(raw.get("item_type") or "other")
            if item_type not in ITEM_TYPES:
                raise CommerceError(422, f"Type invalide sur la ligne {index + 1}.")
            name = str(raw.get("name") or "").strip()
            if not 1 <= len(name) <= 180:
                raise CommerceError(422, f"Le nom de la ligne {index + 1} est obligatoire.")
            quantity = _decimal(raw.get("quantity", 1), f"quantité de la ligne {index + 1}",
                                 minimum=Decimal("0.001"), maximum=Decimal("1000000"))
            quantity = quantity.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            unit_price = _integer(raw.get("unit_price", 0), f"prix de la ligne {index + 1}",
                                  minimum=0, maximum=9_000_000_000_000_000)
            item_description = str(raw.get("description") or "").strip() or None
            if item_description and len(item_description) > 2000:
                raise CommerceError(422, f"La description de la ligne {index + 1} est trop longue.")
            attributes = raw.get("attributes") or {}
            if not isinstance(attributes, dict) or len(attributes) > 40:
                raise CommerceError(422, f"Les caractéristiques de la ligne {index + 1} sont invalides.")
            clean_attributes: dict[str, str | int | float | bool] = {}
            for raw_key, raw_value in attributes.items():
                key = str(raw_key).strip()
                if not 1 <= len(key) <= 64:
                    raise CommerceError(422, f"Une caractéristique de la ligne {index + 1} est invalide.")
                if isinstance(raw_value, bool):
                    clean_attributes[key] = raw_value
                elif isinstance(raw_value, str):
                    value = raw_value.strip()
                    if len(value) > 500:
                        raise CommerceError(422, f"Une caractéristique de la ligne {index + 1} est trop longue.")
                    clean_attributes[key] = value
                elif isinstance(raw_value, int):
                    clean_attributes[key] = raw_value
                elif isinstance(raw_value, float):
                    if not (raw_value == raw_value and abs(raw_value) != float("inf")):
                        raise CommerceError(422, f"Une caractéristique de la ligne {index + 1} est invalide.")
                    clean_attributes[key] = raw_value
                else:
                    raise CommerceError(422, f"Les caractéristiques de la ligne {index + 1} doivent être simples.")
            catalog_id = raw.get("catalog_item_id")
            items.append({
                "catalog_item_id": _uuid(catalog_id, "article catalogue") if catalog_id else None,
                "item_type": item_type,
                "name": name,
                "description": item_description,
                "quantity": str(quantity),
                "unit_price": unit_price,
                "attributes": clean_attributes,
            })
        return {
            "p_customer_id": customer_id,
            "p_operation_type": operation_type,
            "p_title": title,
            "p_description": description,
            "p_currency": str(currency or "XAF").upper(),
            "p_occurred_at": _date(fields.get("occurred_at"), "de l'opération"),
            "p_due_at": _date(fields.get("due_at"), "d'échéance"),
            "p_status": status,
            "p_source": source,
            "p_source_reference": source_reference,
            "p_metadata": metadata,
            "p_items": items,
        }

    def create_operation(self, user_id: str, business_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(user_id, business_id, write=True)
        business = context["business"]
        data = self._validate_operation(fields, str(business.get("currency") or "XAF"))
        params = {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            **data,
        }
        return self._object_rpc("oria_commerce_operation_create_v1", params)

    def list_operations(
        self, user_id: str, business_id: str, *, status: str | None = None,
        customer_id: str | None = None, limit: int = 25, offset: int = 0,
    ) -> list[dict[str, Any]]:
        self._context(user_id, business_id)
        if status is not None and status not in OPERATION_STATUSES:
            raise CommerceError(422, "Statut d'opération invalide.")
        if not 1 <= limit <= 100 or offset < 0:
            raise CommerceError(422, "Pagination invalide.")
        data = self._rpc("oria_commerce_operation_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_status": status,
            "p_customer_id": _uuid(customer_id, "client") if customer_id else None,
            "p_limit": limit,
            "p_offset": offset,
        })
        return _rows(data)

    def get_operation(self, user_id: str, business_id: str, operation_id: str) -> dict[str, Any]:
        self._context(user_id, business_id)
        return self._object_rpc("oria_commerce_operation_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_operation_id": _uuid(operation_id, "opération"),
        })

    def update_operation_status(
        self, user_id: str, business_id: str, operation_id: str, status: str
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        if status not in OPERATION_STATUSES:
            raise CommerceError(422, "Statut d'opération invalide.")
        return self._object_rpc("oria_commerce_operation_status_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_operation_id": _uuid(operation_id, "opération"),
            "p_status": status,
        })

    def create_payment(
        self, user_id: str, business_id: str, operation_id: str, fields: Mapping[str, Any]
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        allowed = {
            "direction", "amount", "payment_method", "status", "payment_reference",
            "note", "parent_payment_id", "source", "source_reference",
        }
        if set(fields) - allowed:
            raise CommerceError(422, "Certains champs du paiement ne sont pas reconnus.")
        direction = str(fields.get("direction") or "payment")
        if direction not in PAYMENT_DIRECTIONS:
            raise CommerceError(422, "Type de mouvement financier invalide.")
        amount = _integer(fields.get("amount"), "montant", minimum=1, maximum=9_000_000_000_000_000)
        method = str(fields.get("payment_method") or "")
        if method not in PAYMENT_METHODS:
            raise CommerceError(422, "Moyen de paiement invalide.")
        status = str(fields.get("status") or "pending")
        if status not in PAYMENT_STATES:
            raise CommerceError(422, "Un paiement doit être en attente ou soumis à vérification.")
        reference = str(fields.get("payment_reference") or "").strip() or None
        note = str(fields.get("note") or "").strip() or None
        if reference and len(reference) > 120:
            raise CommerceError(422, "La référence de paiement est trop longue.")
        if note and len(note) > 2000:
            raise CommerceError(422, "La note de paiement est trop longue.")
        parent_id = fields.get("parent_payment_id")
        if direction == "refund" and not parent_id:
            raise CommerceError(422, "Un remboursement doit référencer le paiement d'origine.")
        if direction == "payment" and parent_id:
            raise CommerceError(422, "Un paiement normal ne doit pas référencer un autre paiement.")
        source = str(fields.get("source") or "manual")
        if source not in {"manual", "assistant", "ticketing"}:
            raise CommerceError(422, "Origine du paiement invalide.")
        source_reference = str(fields.get("source_reference") or "").strip() or None
        if source_reference and len(source_reference) > 180:
            raise CommerceError(422, "La référence source est trop longue.")
        return self._object_rpc("oria_commerce_payment_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_operation_id": _uuid(operation_id, "opération"),
            "p_direction": direction,
            "p_amount": amount,
            "p_payment_method": method,
            "p_status": status,
            "p_payment_reference": reference,
            "p_note": note,
            "p_parent_payment_id": _uuid(parent_id, "paiement d'origine") if parent_id else None,
            "p_source": source,
            "p_source_reference": source_reference,
        })

    def confirm_payment(
        self, user_id: str, business_id: str, payment_id: str,
        *, payment_reference: str | None = None, note: str | None = None,
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        result = self._object_rpc("oria_commerce_payment_confirm_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_payment_id": _uuid(payment_id, "paiement"),
            "p_payment_reference": (payment_reference or "").strip() or None,
            "p_note": (note or "").strip() or None,
            "p_access_token_sha256": digest,
        })
        document = result.get("document")
        if isinstance(document, dict):
            result["document_access_url"] = f"/commerce/public/documents/{token}/pdf"
            try:
                ready = self._ensure_document_pdf(document)
                self._rpc("oria_commerce_document_mark_ready_v1", {
                    "p_user_id": _uuid(user_id, "utilisateur"),
                    "p_business_id": _uuid(business_id, "activité"),
                    "p_document_id": _uuid(document.get("id"), "document"),
                })
                result["document"] = ready
            except Exception:
                # The payment confirmation and receipt record are already committed.
                # The PDF can be generated again on the authenticated/public download route.
                logger.exception("Receipt PDF generation failed for payment %s", payment_id)
                result["document_generation_pending"] = True
        return result

    def reject_payment(
        self, user_id: str, business_id: str, payment_id: str, reason: str
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        cleaned = str(reason or "").strip()
        if not 1 <= len(cleaned) <= 1000:
            raise CommerceError(422, "Indique le motif du rejet.")
        return self._object_rpc("oria_commerce_payment_reject_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_payment_id": _uuid(payment_id, "paiement"),
            "p_reason": cleaned,
        })

    def list_payments(self, user_id: str, business_id: str, operation_id: str) -> list[dict[str, Any]]:
        self._context(user_id, business_id)
        data = self._rpc("oria_commerce_payment_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_operation_id": _uuid(operation_id, "opération"),
        })
        return _rows(data)

    def list_documents(self, user_id: str, business_id: str, operation_id: str) -> list[dict[str, Any]]:
        self._context(user_id, business_id)
        data = self._rpc("oria_commerce_document_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_operation_id": _uuid(operation_id, "opération"),
        })
        return _rows(data)

    def _ensure_document_pdf(self, document: Mapping[str, Any]) -> dict[str, Any]:
        document_id = _uuid(document.get("id"), "document")
        business_id = _uuid(document.get("business_id"), "activité")
        snapshot = document.get("snapshot") if isinstance(document.get("snapshot"), dict) else {}
        path = f"{business_id}/{document_id}/{document_id}.pdf"
        existing = None
        try:
            existing = self.client.storage.from_(BUCKET).download(path)
        except Exception:
            existing = None
        if not existing:
            payload = build_receipt_pdf(snapshot)
            self.client.storage.from_(BUCKET).upload(
                path, payload, {"content-type": "application/pdf", "upsert": "true"}
            )
        return {
            **dict(document),
            "status": "ready",
            "storage_path": path,
        }

    def get_document_pdf(
        self, user_id: str, business_id: str, document_id: str
    ) -> tuple[bytes, str]:
        self._context(user_id, business_id)
        document = self._object_rpc("oria_commerce_document_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_document_id": _uuid(document_id, "document"),
        })
        prepared = self._ensure_document_pdf(document)
        self._rpc("oria_commerce_document_mark_ready_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_document_id": _uuid(document_id, "document"),
        })
        return self._download_pdf(prepared["storage_path"]), str(document.get("document_number") or "recu")

    def get_public_document_pdf(self, access_token: str) -> tuple[bytes, str]:
        if not access_token or len(access_token) > 256:
            raise CommerceError(404, "Document introuvable.")
        digest = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        document = self._object_rpc("oria_commerce_document_public_get_v1", {
            "p_access_token_sha256": digest,
        })
        prepared = self._ensure_document_pdf(document)
        self._rpc("oria_commerce_document_public_mark_ready_v1", {
            "p_access_token_sha256": digest,
        })
        return self._download_pdf(prepared["storage_path"]), str(document.get("document_number") or "recu")

    def _download_pdf(self, path: str) -> bytes:
        try:
            payload = self.client.storage.from_(BUCKET).download(path)
        except Exception as exc:
            logger.exception("ORIA receipt download failed for %s", path)
            raise CommerceError(503, "Le reçu est enregistré mais son PDF est momentanément indisponible.") from exc
        if isinstance(payload, memoryview):
            payload = payload.tobytes()
        if not isinstance(payload, bytes) or not payload.startswith(b"%PDF"):
            raise CommerceError(503, "Le fichier PDF du reçu est invalide.")
        return payload
