from __future__ import annotations

import unittest
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from app.services.oria_assistant_banner_service import (
    AssistantBannerError,
    OriaAssistantBannerService,
)


def _png_bytes(width: int = 800, height: int = 240) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), "white").save(output, format="PNG")
    return output.getvalue()


class _Query:
    def __init__(self, client):
        self.client = client
        self.operation = "select"
        self.values = None
        self.filters = {}

    def select(self, _columns):
        return self

    def update(self, values):
        self.operation = "update"
        self.values = values
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def is_(self, key, value):
        self.filters[key] = None if value == "null" else value
        return self

    def limit(self, _count):
        return self

    def execute(self):
        row = self.client.assistant
        matches = row is not None and all(row.get(key) == value for key, value in self.filters.items())
        if self.operation == "update" and matches:
            row.update(self.values or {})
            return SimpleNamespace(data=[{"id": row["id"], **(self.values or {})}])
        if self.operation == "select" and matches:
            return SimpleNamespace(data=[row.copy()])
        return SimpleNamespace(data=[])


class _Bucket:
    def __init__(self):
        self.uploaded = {}
        self.removed = []

    def upload(self, path, content, file_options=None):
        self.uploaded[path] = {"content": content, "options": file_options or {}}

    def remove(self, paths):
        self.removed.extend(paths)

    def get_public_url(self, path):
        return f"https://example.supabase.co/storage/v1/object/public/oria-assistant-public-banners/{path}"


class _Storage:
    def __init__(self):
        self.bucket = _Bucket()

    def from_(self, _name):
        return self.bucket


class _Client:
    def __init__(self, assistant):
        self.assistant = assistant
        self.storage = _Storage()

    def table(self, _name):
        return _Query(self)


class AssistantBannerServiceTests(unittest.TestCase):
    def setUp(self):
        self.owner_id = str(uuid4())
        self.assistant_id = str(uuid4())
        self.old_path = f"{self.assistant_id}/old-banner.png"
        self.client = _Client({
            "id": self.assistant_id,
            "owner_user_id": self.owner_id,
            "archived_at": None,
            "banner_storage_path": self.old_path,
        })
        self.service = OriaAssistantBannerService(self.client)

    def test_upload_replaces_banner_for_its_owner(self):
        result = self.service.upload_banner(
            self.owner_id, self.assistant_id, _png_bytes(), "image/png",
        )
        self.assertTrue(result["banner_storage_path"].startswith(f"{self.assistant_id}/"))
        self.assertTrue(result["banner_url"].startswith("https://example.supabase.co/"))
        self.assertIn(result["banner_storage_path"], self.client.storage.bucket.uploaded)
        self.assertEqual(self.client.storage.bucket.removed, [self.old_path])
        self.assertEqual(
            self.client.storage.bucket.uploaded[result["banner_storage_path"]]["options"]["content-type"],
            "image/png",
        )

    def test_other_owner_cannot_replace_banner(self):
        with self.assertRaises(AssistantBannerError) as caught:
            self.service.upload_banner(
                str(uuid4()), self.assistant_id, _png_bytes(), "image/png",
            )
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(self.client.storage.bucket.uploaded, {})

    def test_non_image_and_svg_are_rejected(self):
        for content_type in ("image/svg+xml", "application/pdf"):
            with self.subTest(content_type=content_type):
                with self.assertRaises(AssistantBannerError) as caught:
                    self.service.upload_banner(
                        self.owner_id, self.assistant_id, b"<svg></svg>", content_type,
                    )
                self.assertEqual(caught.exception.status_code, 415)

    def test_mismatched_or_corrupt_image_is_rejected(self):
        with self.assertRaises(AssistantBannerError) as caught:
            self.service.upload_banner(
                self.owner_id, self.assistant_id, b"not a png", "image/png",
            )
        self.assertEqual(caught.exception.status_code, 422)

    def test_banner_requires_minimum_dimensions(self):
        with self.assertRaises(AssistantBannerError) as caught:
            self.service.upload_banner(
                self.owner_id, self.assistant_id, _png_bytes(200, 60), "image/png",
            )
        self.assertEqual(caught.exception.status_code, 422)

    def test_archived_assistant_cannot_change_banner(self):
        self.client.assistant["archived_at"] = "2026-12-01T00:00:00+00:00"
        with self.assertRaises(AssistantBannerError) as caught:
            self.service.upload_banner(
                self.owner_id, self.assistant_id, _png_bytes(), "image/png",
            )
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
