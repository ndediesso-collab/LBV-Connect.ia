from __future__ import annotations

import io
import unittest
from datetime import datetime, timezone

from PIL import Image

from app.services.oria_commerce_catalog_service import (
    OriaCommerceCatalogService,
)
from app.services.oria_commerce_service import CommerceError


class FakeCommerce:
    def __init__(self, role: str):
        self.role = role

    def get_context(self, user_id: str, business_id: str):
        return {
            "id": business_id,
            "name": "Activité test",
            "currency": "XAF",
            "member": {"role": self.role, "status": "active"},
        }


class OriaCommerceCatalogServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = OriaCommerceCatalogService(
            supabase_client=object(),
            commerce_service=FakeCommerce("owner"),
        )

    def test_valid_product_fields_keep_activity_currency(self):
        result = self.service._validate_fields({
            "item_type": "product",
            "name": "Toyota Corolla",
            "price_mode": "fixed",
            "price_amount": 40000,
            "availability_status": "available",
        }, "xaf", partial=False)
        self.assertEqual(result["currency"], "XAF")
        self.assertEqual(result["price_amount"], 40000)
        self.assertEqual(result["item_type"], "product")

    def test_price_on_request_does_not_require_numeric_price(self):
        result = self.service._validate_fields({
            "item_type": "service",
            "name": "Coiffure à domicile",
            "price_mode": "on_request",
        }, "XAF", partial=False)
        self.assertNotIn("price_amount", result)

    def test_invalid_negative_price_is_rejected(self):
        with self.assertRaises(CommerceError):
            self.service._validate_fields({
                "item_type": "product",
                "name": "Article",
                "price_mode": "fixed",
                "price_amount": -1,
            }, "XAF", partial=False)

    def test_empty_name_is_rejected(self):
        with self.assertRaises(CommerceError):
            self.service._validate_fields({
                "item_type": "product",
                "name": " ",
                "price_mode": "on_request",
            }, "XAF", partial=False)

    def test_availability_dates_require_explicit_timezone(self):
        with self.assertRaises(CommerceError):
            self.service._validate_fields({
                "item_type": "service",
                "name": "Location",
                "price_mode": "on_request",
                "availability_from": "2026-12-05T09:00:00",
            }, "XAF", partial=False)

    def test_nested_attributes_are_rejected(self):
        with self.assertRaises(CommerceError):
            self.service._validate_fields({
                "item_type": "product",
                "name": "Article",
                "price_mode": "on_request",
                "attributes": {"size": ["S", "M"]},
            }, "XAF", partial=False)

    def test_publication_flag_is_boolean(self):
        result = self.service._validate_fields({
            "item_type": "product",
            "name": "Article",
            "price_mode": "on_request",
            "is_published": True,
        }, "XAF", partial=False)
        self.assertIs(result["is_published"], True)

    def test_valid_png_image_is_accepted(self):
        stream = io.BytesIO()
        Image.new("RGB", (120, 90), "white").save(stream, format="PNG")
        extension = self.service._validate_image(stream.getvalue(), "image/png")
        self.assertEqual(extension, "png")

    def test_declared_mime_must_match_actual_image_format(self):
        stream = io.BytesIO()
        Image.new("RGB", (120, 90), "white").save(stream, format="JPEG")
        with self.assertRaises(CommerceError):
            self.service._validate_image(stream.getvalue(), "image/png")

    def test_oversized_image_is_rejected_before_decode(self):
        with self.assertRaises(CommerceError):
            self.service._validate_image(b"x" * (5 * 1024 * 1024 + 1), "image/jpeg")

    def test_reader_cannot_mutate_catalog(self):
        readonly = OriaCommerceCatalogService(
            supabase_client=object(),
            commerce_service=FakeCommerce("reader"),
        )
        with self.assertRaises(CommerceError) as raised:
            readonly._context("11111111-1111-4111-8111-111111111111",
                              "22222222-2222-4222-8222-222222222222", write=True)
        self.assertEqual(raised.exception.status_code, 403)

    def test_zero_quantity_overrides_available_status(self):
        self.assertEqual(
            self.service._effective_availability({
                "availability_status": "available",
                "quantity_available": 0,
                "availability_from": None,
                "availability_until": None,
            }),
            "sold_out",
        )

    def test_future_availability_window_is_not_promised_now(self):
        future = datetime.now(timezone.utc).replace(microsecond=0)
        future = future.replace(year=future.year + 1).isoformat()
        self.assertEqual(
            self.service._effective_availability({
                "availability_status": "available",
                "quantity_available": 2,
                "availability_from": future,
                "availability_until": None,
            }),
            "unavailable",
        )

    def test_expired_availability_window_is_not_promised(self):
        from datetime import timedelta
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        self.assertEqual(
            self.service._effective_availability({
                "availability_status": "limited",
                "quantity_available": 2,
                "availability_from": None,
                "availability_until": yesterday,
            }),
            "unavailable",
        )

    def test_stale_item_is_flagged_and_missing_content_is_reported(self):
        item = {
            "description": "",
            "price_mode": "on_request",
            "price_amount": None,
            "images": [],
            "availability_status": "available",
            "conditions": "",
            "last_verified_at": None,
        }
        result = self.service._quality(item)
        self.assertTrue(result["is_stale"])
        self.assertIn("description", result["missing_fields"])
        self.assertIn("photo", result["missing_fields"])
        self.assertIn("conditions", result["missing_fields"])
        self.assertNotIn("price", result["missing_fields"])

    def test_recently_verified_item_is_not_stale(self):
        item = {
            "description": "Description",
            "price_mode": "fixed",
            "price_amount": 40000,
            "images": [{"id": "x"}],
            "availability_status": "available",
            "conditions": "Conditions",
            "last_verified_at": datetime.now(timezone.utc).isoformat(),
        }
        result = self.service._quality(item)
        self.assertFalse(result["is_stale"])
        self.assertEqual(result["missing_fields"], [])


if __name__ == "__main__":
    unittest.main()
