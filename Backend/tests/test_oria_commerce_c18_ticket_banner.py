from __future__ import annotations

import unittest
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from app.services.oria_commerce_service import CommerceError
from app.services.oria_assistant_banner_service import AssistantBannerError
from app.services.oria_commerce_ticket_banner_service import (
    BUCKET,
    OriaCommerceTicketBannerService,
)


def _png_bytes(width: int = 800, height: int = 240) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), "white").save(output, format="PNG")
    return output.getvalue()


class FakeBucket:
    def __init__(self):
        self.uploaded = {}
        self.removed = []

    def upload(self, path, content, file_options=None):
        self.uploaded[path] = {"content": content, "options": file_options or {}}

    def remove(self, paths):
        self.removed.extend(paths)

    def get_public_url(self, path):
        return f"https://example.supabase.co/storage/v1/object/public/{BUCKET}/{path}"


class FakeStorage:
    def __init__(self):
        self.bucket = FakeBucket()

    def from_(self, name):
        if name != BUCKET:
            raise AssertionError("Unexpected storage bucket")
        return self.bucket


class FakeTicketingService:
    def __init__(self, event):
        self.event = event
        self.calls = []
        self.deny = False

    def get_event(self, user_id, event_id):
        self.calls.append(("get_event", user_id, event_id))
        if self.deny or event_id != self.event["id"]:
            raise CommerceError(404, "Événement introuvable.")
        return dict(self.event)

    def set_event_banner_path(self, user_id, event_id, path):
        self.calls.append(("set_event_banner_path", user_id, event_id, path))
        if self.deny or event_id != self.event["id"]:
            raise CommerceError(404, "Événement introuvable.")
        self.event["banner_storage_path"] = path
        return {
            "banner_storage_path": path,
            "banner_url": (
                f"https://example.supabase.co/storage/v1/object/public/{BUCKET}/{path}"
                if path else None
            ),
        }


class TicketBannerServiceTests(unittest.TestCase):
    def setUp(self):
        self.user_id = str(uuid4())
        self.event_id = str(uuid4())
        self.old_path = f"{self.event_id}/old-banner.webp"
        self.client = SimpleNamespace(storage=FakeStorage())
        self.ticketing = FakeTicketingService({
            "id": self.event_id,
            "banner_storage_path": self.old_path,
        })
        self.service = OriaCommerceTicketBannerService(self.client, self.ticketing)

    def test_upload_saves_a_new_banner_and_cleans_previous_object(self):
        result = self.service.upload_banner(
            self.user_id, self.event_id, _png_bytes(), "image/png",
        )
        self.assertTrue(result["banner_storage_path"].startswith(self.event_id + "/"))
        self.assertTrue(result["banner_url"].startswith("https://example.supabase.co/"))
        self.assertIn(result["banner_storage_path"], self.client.storage.bucket.uploaded)
        self.assertEqual(self.client.storage.bucket.removed, [self.old_path])
        self.assertEqual(self.client.storage.bucket.uploaded[result["banner_storage_path"]]["options"]["content-type"], "image/png")
        self.assertEqual(self.ticketing.calls[0][0], "get_event")
        self.assertEqual(self.ticketing.calls[1][0], "set_event_banner_path")

    def test_user_without_event_access_cannot_upload(self):
        self.ticketing.deny = True
        with self.assertRaises(CommerceError):
            self.service.upload_banner(
                self.user_id, self.event_id, _png_bytes(), "image/png",
            )
        self.assertEqual(self.client.storage.bucket.uploaded, [])

    def test_non_image_and_invalid_images_are_rejected_before_storage(self):
        for content, mime, expected in (
            (b"<svg></svg>", "image/svg+xml", 415),
            (b"not an image", "image/png", 422),
        ):
            with self.subTest(mime=mime):
                with self.assertRaises(AssistantBannerError) as caught:
                    self.service.upload_banner(self.user_id, self.event_id, content, mime)
                self.assertEqual(caught.exception.status_code, expected)
        self.assertEqual(self.client.storage.bucket.uploaded, {})

    def test_banner_requires_minimum_dimensions(self):
        with self.assertRaises(AssistantBannerError) as caught:
            self.service.upload_banner(
                self.user_id, self.event_id, _png_bytes(200, 60), "image/png",
            )
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(self.client.storage.bucket.uploaded, {})

    def test_delete_clears_only_the_current_event_banner(self):
        result = self.service.delete_banner(self.user_id, self.event_id)
        self.assertIsNone(result["banner_storage_path"])
        self.assertIsNone(result["banner_url"])
        self.assertEqual(self.client.storage.bucket.removed, [self.old_path])
        self.assertEqual(self.ticketing.calls[-1], ("set_event_banner_path", self.user_id, self.event_id, None))


if __name__ == "__main__":
    unittest.main()
