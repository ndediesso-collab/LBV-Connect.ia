"""Owner-managed banner images displayed only on public ORIA ticketing pages."""
from __future__ import annotations

import logging
from uuid import UUID, uuid4
from typing import Any

from app.services.oria_assistant_banner_service import (
    AssistantBannerError,
    OriaAssistantBannerService,
)
from app.services.oria_commerce_service import CommerceError
from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService

logger = logging.getLogger("oria.commerce.ticketing.banner")
BUCKET = "oria-commerce-ticket-banners"


def _ticket_banner_url(client: Any, storage_path: str | None) -> str | None:
    path = str(storage_path or "").strip()
    if not path:
        return None
    try:
        value = client.storage.from_(BUCKET).get_public_url(path)
    except Exception:
        logger.exception("ORIA Commerce ticket banner public URL generation failed")
        return None
    if isinstance(value, dict):
        nested = value.get("data") if isinstance(value.get("data"), dict) else {}
        value = value.get("publicUrl") or value.get("public_url") or nested.get("publicUrl")
    return str(value) if value else None


class OriaCommerceTicketBannerService:
    def __init__(
        self,
        supabase_client: Any,
        ticketing_service: OriaCommerceTicketingService | None = None,
    ):
        self.client = supabase_client
        self.ticketing = ticketing_service or OriaCommerceTicketingService(supabase_client)

    def _remove_object(self, path: str | None) -> None:
        if not path:
            return
        try:
            self.client.storage.from_(BUCKET).remove([path])
        except Exception:
            logger.exception("ORIA Commerce orphan ticket banner cleanup failed")

    def upload_banner(
        self,
        user_id: str,
        event_id: str,
        content: bytes,
        content_type: str,
    ) -> dict[str, Any]:
        event_uuid = str(UUID(str(event_id)))
        owner_uuid = str(UUID(str(user_id)))
        _, extension = OriaAssistantBannerService._validate_image(content, content_type)
        event = self.ticketing.get_event(owner_uuid, event_uuid)
        previous_path = str(event.get("banner_storage_path") or "") or None
        new_path = f"{event_uuid}/{uuid4().hex}.{extension}"

        try:
            self.client.storage.from_(BUCKET).upload(
                new_path,
                content,
                file_options={
                    "content-type": content_type,
                    "cache-control": "31536000",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            logger.exception("ORIA Commerce ticket banner upload failed")
            raise AssistantBannerError(503, "Impossible d'enregistrer la bannière de billetterie.") from exc

        try:
            updated = self.ticketing.set_event_banner_path(owner_uuid, event_uuid, new_path)
            banner_url = updated.get("banner_url") or _ticket_banner_url(self.client, new_path)
            if not banner_url:
                raise AssistantBannerError(503, "La bannière est enregistrée, mais son URL publique est indisponible.")
        except Exception:
            self._remove_object(new_path)
            raise

        if previous_path and previous_path != new_path:
            self._remove_object(previous_path)
        return {"banner_storage_path": new_path, "banner_url": banner_url}

    def delete_banner(self, user_id: str, event_id: str) -> dict[str, Any]:
        event_uuid = str(UUID(str(event_id)))
        owner_uuid = str(UUID(str(user_id)))
        event = self.ticketing.get_event(owner_uuid, event_uuid)
        previous_path = str(event.get("banner_storage_path") or "") or None
        updated = self.ticketing.set_event_banner_path(owner_uuid, event_uuid, None)
        self._remove_object(previous_path)
        return {"banner_storage_path": None, "banner_url": updated.get("banner_url")}
