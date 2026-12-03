"""Owner-managed public banner images for ORIA Assistant pages."""
from __future__ import annotations

import logging
from io import BytesIO
from typing import Any
from uuid import UUID, uuid4

from PIL import Image

logger = logging.getLogger("oria.assistant.banner")

BUCKET = "oria-assistant-public-banners"
MAX_BANNER_BYTES = 5 * 1024 * 1024
_ALLOWED_IMAGES = {
    "image/jpeg": ("JPEG", "jpg"),
    "image/png": ("PNG", "png"),
    "image/webp": ("WEBP", "webp"),
}
MAX_BANNER_PIXELS = 25_000_000


class AssistantBannerError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _first(data: Any) -> dict[str, Any] | None:
    if isinstance(data, list):
        data = data[0] if data else None
    return data if isinstance(data, dict) else None


def public_banner_url(client: Any, storage_path: str | None) -> str | None:
    """Build the public delivery URL without exposing any storage write capability."""
    path = str(storage_path or "").strip()
    if not path:
        return None
    try:
        value = client.storage.from_(BUCKET).get_public_url(path)
    except Exception:
        logger.exception("ORIA Assistant banner public URL generation failed")
        return None
    if isinstance(value, dict):
        nested = value.get("data") if isinstance(value.get("data"), dict) else {}
        value = value.get("publicUrl") or value.get("public_url") or nested.get("publicUrl")
    return str(value) if value else None


class OriaAssistantBannerService:
    def __init__(self, supabase_client: Any | None = None):
        if supabase_client is None:
            from app.core.supabase import supabase as default_supabase
            supabase_client = default_supabase
        self.client = supabase_client

    def _get_owned_assistant(self, owner_user_id: str, assistant_id: str) -> dict[str, Any]:
        try:
            response = (
                self.client.table("oria_assistants")
                .select("id,owner_user_id,archived_at,banner_storage_path")
                .eq("id", assistant_id)
                .eq("owner_user_id", owner_user_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            logger.exception("ORIA Assistant banner ownership lookup failed")
            raise AssistantBannerError(503, "Impossible de vérifier les droits sur cet assistant.") from exc
        assistant = _first(getattr(response, "data", None))
        if assistant is None:
            raise AssistantBannerError(404, "Assistant introuvable.")
        if assistant.get("archived_at") is not None:
            raise AssistantBannerError(409, "Cet assistant est archivé. Restaurez-le avant de modifier sa bannière.")
        return assistant

    @staticmethod
    def _validate_image(content: bytes, content_type: str) -> tuple[str, str]:
        if content_type not in _ALLOWED_IMAGES:
            raise AssistantBannerError(415, "Format non accepté. Utilise une image JPG, PNG ou WebP.")
        if not content:
            raise AssistantBannerError(422, "Le fichier image est vide.")
        if len(content) > MAX_BANNER_BYTES:
            raise AssistantBannerError(413, "L'image dépasse la limite de 5 Mo.")

        expected_format, extension = _ALLOWED_IMAGES[content_type]
        try:
            with Image.open(BytesIO(content)) as image:
                actual_format = image.format
                width, height = image.size
                image.verify()
        except Exception as exc:
            raise AssistantBannerError(422, "Le fichier transmis n'est pas une image valide.") from exc

        if actual_format != expected_format:
            raise AssistantBannerError(415, "Le contenu du fichier ne correspond pas à son format déclaré.")
        if width < 320 or height < 80:
            raise AssistantBannerError(422, "L'image doit mesurer au minimum 320 × 80 pixels.")
        if width * height > MAX_BANNER_PIXELS:
            raise AssistantBannerError(413, "Les dimensions de l'image sont trop importantes.")
        return expected_format, extension

    def _remove_object(self, storage_path: str | None) -> None:
        if not storage_path:
            return
        try:
            self.client.storage.from_(BUCKET).remove([storage_path])
        except Exception:
            # Metadata is already updated; a failed cleanup leaves only an orphaned
            # public image and must not turn a successful user action into a failure.
            logger.exception("ORIA Assistant orphan banner cleanup failed")

    def upload_banner(
        self,
        owner_user_id: str,
        assistant_id: str,
        content: bytes,
        content_type: str,
    ) -> dict[str, Any]:
        owner = str(UUID(str(owner_user_id)))
        assistant_id = str(UUID(str(assistant_id)))
        _, extension = self._validate_image(content, content_type)
        assistant = self._get_owned_assistant(owner, assistant_id)
        old_path = str(assistant.get("banner_storage_path") or "") or None
        new_path = f"{assistant_id}/{uuid4().hex}.{extension}"
        bucket = self.client.storage.from_(BUCKET)

        try:
            bucket.upload(
                new_path,
                content,
                file_options={
                    "content-type": content_type,
                    "cache-control": "31536000",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            logger.exception("ORIA Assistant banner upload failed")
            raise AssistantBannerError(503, "Impossible d'enregistrer l'image de bannière.") from exc

        try:
            response = (
                self.client.table("oria_assistants")
                .update({"banner_storage_path": new_path})
                .eq("id", assistant_id)
                .eq("owner_user_id", owner)
                .is_("archived_at", "null")
                .select("id,banner_storage_path")
                .execute()
            )
            updated = _first(getattr(response, "data", None))
            if updated is None:
                raise AssistantBannerError(409, "L'assistant a changé d'état. Recharge la page puis réessaie.")
        except AssistantBannerError:
            self._remove_object(new_path)
            raise
        except Exception as exc:
            self._remove_object(new_path)
            logger.exception("ORIA Assistant banner metadata update failed")
            raise AssistantBannerError(503, "L'image a été envoyée, mais son association à l'assistant a échoué.") from exc

        if old_path and old_path != new_path:
            self._remove_object(old_path)
        url = public_banner_url(self.client, new_path)
        if not url:
            raise AssistantBannerError(503, "L'image est enregistrée, mais son URL publique est momentanément indisponible.")
        return {"banner_storage_path": new_path, "banner_url": url}

    def delete_banner(self, owner_user_id: str, assistant_id: str) -> dict[str, Any]:
        owner = str(UUID(str(owner_user_id)))
        assistant_id = str(UUID(str(assistant_id)))
        assistant = self._get_owned_assistant(owner, assistant_id)
        old_path = str(assistant.get("banner_storage_path") or "") or None
        if not old_path:
            return {"banner_storage_path": None, "banner_url": None}

        try:
            response = (
                self.client.table("oria_assistants")
                .update({"banner_storage_path": None})
                .eq("id", assistant_id)
                .eq("owner_user_id", owner)
                .is_("archived_at", "null")
                .select("id")
                .execute()
            )
            if _first(getattr(response, "data", None)) is None:
                raise AssistantBannerError(409, "L'assistant a changé d'état. Recharge la page puis réessaie.")
        except AssistantBannerError:
            raise
        except Exception as exc:
            logger.exception("ORIA Assistant banner metadata deletion failed")
            raise AssistantBannerError(503, "Impossible de retirer la bannière pour le moment.") from exc

        self._remove_object(old_path)
        return {"banner_storage_path": None, "banner_url": None}
