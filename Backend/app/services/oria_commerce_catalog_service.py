"""Private catalog management and public catalog projection for ORIA Activity."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Mapping
from uuid import UUID, uuid4

from PIL import Image

from app.services.oria_commerce_service import CommerceError, OriaCommerceService

logger = logging.getLogger("oria.commerce.catalog")

BUCKET = "oria-commerce-catalog-media"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
ALLOWED_IMAGES = {
    "image/jpeg": ("JPEG", "jpg"),
    "image/png": ("PNG", "png"),
    "image/webp": ("WEBP", "webp"),
}
ITEM_TYPES = {"product", "service"}
PRICE_MODES = {"fixed", "from", "on_request"}
AVAILABILITY_STATUSES = {"available", "limited", "sold_out", "unavailable", "on_request"}
WRITE_ROLES = {"owner", "admin", "operator"}


def _first(data: Any) -> dict[str, Any] | None:
    if isinstance(data, list):
        data = data[0] if data else None
    return data if isinstance(data, dict) else None


def _rows(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _as_uuid(value: str, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {field} invalide.") from exc


def _parse_date(value: Any, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise CommerceError(422, f"Date {field} invalide.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CommerceError(422, f"La date {field} doit inclure un fuseau horaire.") from None
    return parsed.astimezone(timezone.utc).isoformat()


def _public_image_url(client: Any, path: str | None) -> str | None:
    if not path:
        return None
    try:
        value = client.storage.from_(BUCKET).get_public_url(path)
        if isinstance(value, dict):
            nested = value.get("data") if isinstance(value.get("data"), dict) else {}
            value = value.get("publicUrl") or value.get("public_url") or nested.get("publicUrl")
        return str(value) if value else None
    except Exception:
        logger.exception("ORIA catalog public image URL generation failed")
        return None


class OriaCommerceCatalogService:
    """All management reads/writes are tenant-scoped after Commerce membership checks."""

    def __init__(self, supabase_client: Any, commerce_service: OriaCommerceService | None = None):
        self.client = supabase_client
        self.commerce_service = commerce_service or OriaCommerceService(supabase_client)

    def _context(self, user_id: str, business_id: str, *, write: bool = False) -> dict[str, Any]:
        context = self.commerce_service.get_context(user_id, business_id)
        member = context.get("member") if isinstance(context.get("member"), dict) else {}
        role = str(member.get("role") or context.get("role") or "")
        if write and role not in WRITE_ROLES:
            raise CommerceError(403, "Ton rôle ne permet pas de modifier le catalogue de cette activité.")
        if not write and not role:
            raise CommerceError(403, "Accès refusé à cette activité.")
        business = context.get("business") if isinstance(context.get("business"), dict) else context
        return {"role": role, "business": business}

    @staticmethod
    def _validate_fields(fields: Mapping[str, Any], currency: str, *, partial: bool) -> dict[str, Any]:
        allowed = {
            "item_type", "name", "description", "category", "price_mode", "price_amount",
            "price_unit", "availability_status", "quantity_available", "availability_note",
            "availability_from", "availability_until", "conditions", "attributes", "is_published",
        }
        if not fields or set(fields) - allowed:
            raise CommerceError(422, "Les champs du produit ou service sont invalides.")
        data: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            data[key] = value

        if not partial or "item_type" in data:
            item_type = data.get("item_type")
            if item_type not in ITEM_TYPES:
                raise CommerceError(422, "Choisis un type produit ou service.")
        if not partial or "name" in data:
            name = str(data.get("name") or "").strip()
            if not 1 <= len(name) <= 160:
                raise CommerceError(422, "Le nom doit contenir entre 1 et 160 caractères.")
            data["name"] = name

        for key, limit in (("description", 5000), ("conditions", 3000), ("availability_note", 1000), ("category", 100), ("price_unit", 40)):
            if key in data:
                value = str(data[key] or "").strip()
                if len(value) > limit:
                    raise CommerceError(422, f"Le champ {key} est trop long.")
                data[key] = value or None

        if "price_mode" in data and data["price_mode"] not in PRICE_MODES:
            raise CommerceError(422, "Mode de tarification invalide.")
        if "price_amount" in data and data["price_amount"] is not None:
            try:
                amount = int(data["price_amount"])
            except (TypeError, ValueError):
                raise CommerceError(422, "Le prix doit être un nombre entier.") from None
            if amount < 0 or amount > 9_000_000_000_000_000:
                raise CommerceError(422, "Le prix est hors limites.")
            data["price_amount"] = amount

        if "availability_status" in data and data["availability_status"] not in AVAILABILITY_STATUSES:
            raise CommerceError(422, "Statut de disponibilité invalide.")
        if "quantity_available" in data and data["quantity_available"] is not None:
            try:
                quantity = int(data["quantity_available"])
            except (TypeError, ValueError):
                raise CommerceError(422, "La quantité doit être un nombre entier.") from None
            if quantity < 0 or quantity > 2_000_000_000:
                raise CommerceError(422, "La quantité est hors limites.")
            data["quantity_available"] = quantity

        if "availability_from" in data:
            data["availability_from"] = _parse_date(data["availability_from"], "de début")
        if "availability_until" in data:
            data["availability_until"] = _parse_date(data["availability_until"], "de fin")
        if data.get("availability_from") and data.get("availability_until"):
            if datetime.fromisoformat(data["availability_until"]) <= datetime.fromisoformat(data["availability_from"]):
                raise CommerceError(422, "La fin de disponibilité doit être postérieure au début.")

        if "attributes" in data:
            attributes = data["attributes"]
            if not isinstance(attributes, dict) or len(attributes) > 40:
                raise CommerceError(422, "Les caractéristiques doivent être un objet contenant au plus 40 champs.")
            clean: dict[str, str | int | float | bool] = {}
            for raw_key, raw_value in attributes.items():
                key = str(raw_key).strip()
                if not 1 <= len(key) <= 64:
                    raise CommerceError(422, "Un nom de caractéristique est invalide.")
                if isinstance(raw_value, bool):
                    clean[key] = raw_value
                elif isinstance(raw_value, (str, int, float)):
                    value = str(raw_value).strip() if isinstance(raw_value, str) else raw_value
                    if isinstance(value, str) and len(value) > 500:
                        raise CommerceError(422, "Une caractéristique est trop longue.")
                    clean[key] = value
                else:
                    raise CommerceError(422, "Les caractéristiques doivent être simples (texte, nombre ou booléen).")
            data["attributes"] = clean

        if "is_published" in data:
            data["is_published"] = bool(data["is_published"])
        data["currency"] = currency.upper()
        return data

    def _attach_media(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ids = [str(item["id"]) for item in items if item.get("id")]
        media_map: dict[str, list[dict[str, Any]]] = {item_id: [] for item_id in ids}
        if ids:
            rows = _rows(
                self.client.table("oria_commerce_catalog_media")
                .select("id,business_id,catalog_item_id,storage_path,content_type,file_size_bytes,alt_text,sort_order,is_cover,created_at")
                .in_("catalog_item_id", ids)
                .order("sort_order")
                .execute().data
            )
            for row in rows:
                row["image_url"] = _public_image_url(self.client, row.get("storage_path"))
                media_map.setdefault(str(row["catalog_item_id"]), []).append(row)
        for item in items:
            item["images"] = media_map.get(str(item.get("id")), [])
            item.update(self._quality(item))
        return items

    @staticmethod
    def _quality(item: Mapping[str, Any]) -> dict[str, Any]:
        checks = {
            "description": bool(str(item.get("description") or "").strip()),
            "price": item.get("price_mode") == "on_request" or item.get("price_amount") is not None,
            "photo": bool(item.get("images")),
            "availability": bool(item.get("availability_status")),
            "conditions": bool(str(item.get("conditions") or "").strip()),
        }
        verified = item.get("last_verified_at")
        try:
            stale = not verified or datetime.fromisoformat(str(verified).replace("Z", "+00:00")) < datetime.now(timezone.utc) - timedelta(days=30)
        except ValueError:
            stale = True
        return {
            "completeness": checks,
            "missing_fields": [key for key, value in checks.items() if not value],
            "is_stale": stale,
        }

    def list_items(self, user_id: str, business_id: str, *, include_archived: bool = False) -> list[dict[str, Any]]:
        self._context(user_id, business_id)
        query = (
            self.client.table("oria_commerce_catalog_items").select("*")
            .eq("business_id", _as_uuid(business_id, "activité"))
        )
        if not include_archived:
            query = query.is_("archived_at", "null")
        try:
            items = _rows(query.order("updated_at", desc=True).limit(250).execute().data)
            return self._attach_media(items)
        except CommerceError:
            raise
        except Exception as exc:
            logger.exception("ORIA catalog list failed")
            raise CommerceError(503, "Impossible de charger le catalogue pour le moment.") from exc

    def create_item(self, user_id: str, business_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(user_id, business_id, write=True)
        business = context["business"]
        currency = str(business.get("currency") or "XAF").upper()
        data = self._validate_fields(fields, currency, partial=False)
        if data.get("price_mode", "fixed") == "on_request":
            data["price_amount"] = None
        elif data.get("price_amount") is None:
            raise CommerceError(422, "Renseigne un prix ou choisis « Tarif sur demande ».")
        data.update({
            "business_id": _as_uuid(business_id, "activité"),
            "created_by_user_id": _as_uuid(user_id, "utilisateur"),
        })
        try:
            item = _first(
                self.client.table("oria_commerce_catalog_items")
                .insert(data).select("*").execute().data
            )
            if item is None:
                raise CommerceError(503, "La fiche catalogue n'a pas été enregistrée.")
            return self._attach_media([item])[0]
        except CommerceError:
            raise
        except Exception as exc:
            logger.exception("ORIA catalog item creation failed")
            raise CommerceError(503, "Impossible de créer cette fiche catalogue.") from exc

    def update_item(self, user_id: str, business_id: str, item_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(user_id, business_id, write=True)
        existing = _first(
            self.client.table("oria_commerce_catalog_items").select("*")
            .eq("id", _as_uuid(item_id, "élément"))
            .eq("business_id", _as_uuid(business_id, "activité"))
            .is_("archived_at", "null").limit(1).execute().data
        )
        if existing is None:
            raise CommerceError(404, "Produit ou service introuvable.")
        data = self._validate_fields(fields, str(context["business"].get("currency") or existing.get("currency") or "XAF"), partial=True)
        if data.get("price_mode", existing.get("price_mode")) == "on_request":
            data["price_amount"] = None
        elif "price_mode" in data and data["price_mode"] != "on_request" and data.get("price_amount", existing.get("price_amount")) is None:
            raise CommerceError(422, "Renseigne un prix ou choisis « Tarif sur demande ».")
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            item = _first(
                self.client.table("oria_commerce_catalog_items").update(data)
                .eq("id", item_id).eq("business_id", business_id).is_("archived_at", "null")
                .select("*").execute().data
            )
            if item is None:
                raise CommerceError(409, "La fiche a changé. Recharge le catalogue.")
            return self._attach_media([item])[0]
        except CommerceError:
            raise
        except Exception as exc:
            logger.exception("ORIA catalog item update failed")
            raise CommerceError(503, "Impossible de modifier cette fiche catalogue.") from exc

    def archive_item(self, user_id: str, business_id: str, item_id: str) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        try:
            item = _first(
                self.client.table("oria_commerce_catalog_items").update({
                    "is_published": False,
                    "archived_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("id", _as_uuid(item_id, "élément"))
                .eq("business_id", _as_uuid(business_id, "activité"))
                .is_("archived_at", "null").select("id").execute().data
            )
            if item is None:
                raise CommerceError(404, "Produit ou service introuvable.")
            return {"success": True, "archived": True}
        except CommerceError:
            raise
        except Exception as exc:
            logger.exception("ORIA catalog archive failed")
            raise CommerceError(503, "Impossible d'archiver cette fiche catalogue.") from exc

    def verify_item(self, user_id: str, business_id: str, item_id: str) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        try:
            item = _first(
                self.client.table("oria_commerce_catalog_items").update({
                    "last_verified_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("id", _as_uuid(item_id, "élément"))
                .eq("business_id", _as_uuid(business_id, "activité"))
                .is_("archived_at", "null").select("*").execute().data
            )
            if item is None:
                raise CommerceError(404, "Produit ou service introuvable.")
            return self._attach_media([item])[0]
        except CommerceError:
            raise
        except Exception as exc:
            logger.exception("ORIA catalog verification failed")
            raise CommerceError(503, "Impossible de mettre à jour la date de vérification.") from exc

    @staticmethod
    def _validate_image(content: bytes, content_type: str) -> str:
        if content_type not in ALLOWED_IMAGES:
            raise CommerceError(415, "Format non accepté. Utilise une image JPG, PNG ou WebP.")
        if not content:
            raise CommerceError(422, "Le fichier image est vide.")
        if len(content) > MAX_IMAGE_BYTES:
            raise CommerceError(413, "L'image dépasse la limite de 5 Mo.")
        expected_format, extension = ALLOWED_IMAGES[content_type]
        try:
            with Image.open(BytesIO(content)) as image:
                actual_format = image.format
                width, height = image.size
                image.verify()
        except Exception as exc:
            raise CommerceError(422, "Le fichier transmis n'est pas une image valide.") from exc
        if actual_format != expected_format:
            raise CommerceError(415, "Le contenu ne correspond pas au format annoncé.")
        if width < 80 or height < 80 or width * height > MAX_IMAGE_PIXELS:
            raise CommerceError(422, "L'image doit mesurer au moins 80 × 80 pixels et rester sous 25 mégapixels.")
        return extension

    def upload_media(
        self, user_id: str, business_id: str, item_id: str,
        content: bytes, content_type: str, alt_text: str = "",
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        item_id = _as_uuid(item_id, "élément")
        business_id = _as_uuid(business_id, "activité")
        item = _first(
            self.client.table("oria_commerce_catalog_items").select("id")
            .eq("id", item_id).eq("business_id", business_id)
            .is_("archived_at", "null").limit(1).execute().data
        )
        if item is None:
            raise CommerceError(404, "Produit ou service introuvable.")
        extension = self._validate_image(content, content_type)
        name = uuid4().hex
        storage_path = f"{business_id}/{item_id}/{name}.{extension}"
        try:
            self.client.storage.from_(BUCKET).upload(
                storage_path, content,
                file_options={
                    "content-type": content_type,
                    "cache-control": "31536000",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            logger.exception("ORIA catalog image upload failed")
            raise CommerceError(503, "Impossible d'enregistrer la photographie.") from exc
        try:
            existing_cover = _rows(
                self.client.table("oria_commerce_catalog_media").select("id")
                .eq("business_id", business_id).eq("catalog_item_id", item_id)
                .eq("is_cover", True).execute().data
            )
            is_cover = not existing_cover
            if is_cover:
                self.client.table("oria_commerce_catalog_media").update({"is_cover": False}) \
                    .eq("business_id", business_id).eq("catalog_item_id", item_id).eq("is_cover", True).execute()
            media = _first(
                self.client.table("oria_commerce_catalog_media").insert({
                    "business_id": business_id,
                    "catalog_item_id": item_id,
                    "storage_path": storage_path,
                    "content_type": content_type,
                    "file_size_bytes": len(content),
                    "alt_text": (alt_text or "").strip()[:240] or None,
                    "is_cover": is_cover,
                    "created_by_user_id": user_id,
                }).select("*").execute().data
            )
            if media is None:
                raise CommerceError(503, "La photo a été envoyée, mais son association a échoué.")
            media["image_url"] = _public_image_url(self.client, storage_path)
            return media
        except Exception as exc:
            try:
                self.client.storage.from_(BUCKET).remove([storage_path])
            except Exception:
                logger.exception("ORIA catalog orphan image cleanup failed")
            if isinstance(exc, CommerceError):
                raise
            logger.exception("ORIA catalog image metadata save failed")
            raise CommerceError(503, "Impossible d'associer cette photo à la fiche.") from exc

    def delete_media(self, user_id: str, business_id: str, media_id: str) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        media = _first(
            self.client.table("oria_commerce_catalog_media").select("id,storage_path")
            .eq("id", _as_uuid(media_id, "photo"))
            .eq("business_id", _as_uuid(business_id, "activité")).limit(1).execute().data
        )
        if media is None:
            raise CommerceError(404, "Photo introuvable.")
        try:
            self.client.table("oria_commerce_catalog_media").delete().eq("id", media_id).eq("business_id", business_id).execute()
            try:
                self.client.storage.from_(BUCKET).remove([media["storage_path"]])
            except Exception:
                logger.exception("ORIA catalog orphan image cleanup failed")
            return {"success": True}
        except Exception as exc:
            logger.exception("ORIA catalog media delete failed")
            raise CommerceError(503, "Impossible de supprimer cette photo.") from exc

    @staticmethod
    def _effective_availability(item: Mapping[str, Any]) -> str:
        status = str(item.get("availability_status") or "on_request")
        if status in {"sold_out", "unavailable", "on_request"}:
            return status
        quantity = item.get("quantity_available")
        if quantity is not None:
            try:
                if int(quantity) <= 0:
                    return "sold_out"
            except (TypeError, ValueError):
                return "unavailable"
        now = datetime.now(timezone.utc)
        for field, comparison in (("availability_from", "future"), ("availability_until", "past")):
            raw = item.get(field)
            if raw:
                try:
                    value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    if value.tzinfo is None or value.utcoffset() is None:
                        return "unavailable"
                except ValueError:
                    return "unavailable"
                if comparison == "future" and now < value:
                    return "unavailable"
                if comparison == "past" and now >= value:
                    return "unavailable"
        return status

    def list_public_items(self, business_id: str) -> list[dict[str, Any]]:
        try:
            items = _rows(
                self.client.table("oria_commerce_catalog_items").select("*")
                .eq("business_id", _as_uuid(business_id, "activité"))
                .eq("is_published", True).is_("archived_at", "null")
                .order("updated_at", desc=True).limit(100).execute().data
            )
            attached = self._attach_media(items)
            public_fields = (
                "id", "item_type", "name", "description", "category", "price_mode",
                "price_amount", "currency", "price_unit", "availability_status",
                "quantity_available", "availability_note", "availability_from",
                "availability_until", "conditions", "attributes",
            )
            result: list[dict[str, Any]] = []
            for item in attached:
                public_item = {key: item.get(key) for key in public_fields}
                public_item["availability_status"] = self._effective_availability(item)
                public_item["images"] = [
                    {
                        "id": image.get("id"),
                        "image_url": image.get("image_url"),
                        "alt_text": image.get("alt_text"),
                        "is_cover": bool(image.get("is_cover")),
                        "sort_order": image.get("sort_order") or 0,
                    }
                    for image in item.get("images", [])
                ]
                result.append(public_item)
            return result
        except Exception as exc:
            logger.exception("ORIA public catalog lookup failed")
            raise CommerceError(503, "Le catalogue public est momentanément indisponible.") from exc

    def catalog_context(self, business_id: str) -> list[dict[str, Any]]:
        """Small prompt projection: only published, active and currently available facts."""
        items = self.list_public_items(business_id)
        context: list[dict[str, Any]] = []
        for item in items:
            context.append({
                "name": item.get("name"),
                "type": item.get("item_type"),
                "description": item.get("description"),
                "category": item.get("category"),
                "price_mode": item.get("price_mode"),
                "price_amount": item.get("price_amount"),
                "currency": item.get("currency"),
                "price_unit": item.get("price_unit"),
                "availability_status": item.get("availability_status"),
                "quantity_available": item.get("quantity_available"),
                "availability_note": item.get("availability_note"),
                "availability_from": item.get("availability_from"),
                "availability_until": item.get("availability_until"),
                "conditions": item.get("conditions"),
                "attributes": item.get("attributes") or {},
            })
        return context
