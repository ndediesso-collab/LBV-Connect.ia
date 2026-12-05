from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from app.services.oria_commerce_operations_service import (
    OriaCommerceOperationsService,
    build_receipt_pdf,
)
from app.services.oria_commerce_service import CommerceError


USER_ID = "11111111-1111-4111-8111-111111111111"
BUSINESS_ID = "22222222-2222-4222-8222-222222222222"
CUSTOMER_ID = "33333333-3333-4333-8333-333333333333"
OPERATION_ID = "44444444-4444-4444-8444-444444444444"
PAYMENT_ID = "55555555-5555-4555-8555-555555555555"
DOCUMENT_ID = "66666666-6666-4666-8666-666666666666"


class FakeCommerce:
    def __init__(self, role: str = "owner"):
        self.role = role

    def get_context(self, user_id: str, business_id: str):
        return {
            "business": {"id": business_id, "name": "Activité de test", "currency": "XAF"},
            "member": {"role": self.role, "status": "active"},
        }


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeQuery:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return self.response


class FakeStorage:
    def __init__(self):
        self.uploads: list[tuple[str, bytes, dict]] = []

    def from_(self, bucket: str):
        self.bucket = bucket
        return self

    def download(self, path: str):
        raise FileNotFoundError(path)

    def upload(self, path: str, payload: bytes, options: dict):
        self.uploads.append((path, payload, options))
        return {"path": path}


class FakeClient:
    def __init__(self, confirm_response=None):
        self.calls: list[tuple[str, dict]] = []
        self.storage = FakeStorage()
        self.confirm_response = confirm_response or {
            "id": PAYMENT_ID,
            "status": "confirmed",
            "direction": "payment",
            "document": {
                "id": DOCUMENT_ID,
                "business_id": BUSINESS_ID,
                "document_number": "REC-261205-000001",
                "document_type": "receipt",
                "snapshot": {
                    "document_number": "REC-261205-000001",
                    "balance_due": 90000,
                    "business": {"name": "Activité de test"},
                    "customer": {"display_name": "Jean Mba"},
                    "operation": {
                        "reference": "OP-2612-ABCDEFGH",
                        "title": "Location Toyota",
                        "operation_type": "rental",
                        "total_amount": 120000,
                        "currency": "XAF",
                    },
                    "payment": {
                        "amount": 30000,
                        "currency": "XAF",
                        "payment_method": "airtel_money",
                        "payment_reference": "AM-12345",
                        "confirmed_at": "2026-12-05T10:00:00+00:00",
                    },
                },
            },
        }

    def rpc(self, name: str, params: dict):
        self.calls.append((name, params))
        if name == "oria_commerce_payment_confirm_v1":
            data = self.confirm_response
        elif name == "oria_commerce_document_mark_ready_v1":
            data = {"id": DOCUMENT_ID, "status": "ready"}
        else:
            data = {"id": OPERATION_ID}
        return FakeQuery(FakeResponse(data))


class OriaCommerceOperationsValidationTests(unittest.TestCase):
    def setUp(self):
        self.service = OriaCommerceOperationsService(
            FakeClient(),
            commerce_service=FakeCommerce("owner"),
        )

    def valid_operation(self):
        return {
            "customer_id": CUSTOMER_ID,
            "operation_type": "rental",
            "title": "Location Toyota Corolla",
            "description": "Trois jours",
            "occurred_at": datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc),
            "due_at": datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc),
            "metadata": {"vehicle": "Toyota Corolla", "days": 3},
            "items": [
                {
                    "item_type": "rental",
                    "name": "Toyota Corolla — 3 jours",
                    "quantity": Decimal("3"),
                    "unit_price": 40000,
                    "attributes": {"days": 3},
                }
            ],
        }

    def test_operation_validation_normalizes_dates_and_preserves_line_snapshots(self):
        result = self.service._validate_operation(self.valid_operation(), "xaf")
        self.assertEqual(result["p_currency"], "XAF")
        self.assertEqual(result["p_customer_id"], CUSTOMER_ID)
        self.assertEqual(result["p_items"][0]["quantity"], "3.000")
        self.assertEqual(result["p_items"][0]["unit_price"], 40000)
        self.assertTrue(result["p_occurred_at"].endswith("+00:00"))

    def test_operation_requires_customer(self):
        fields = self.valid_operation()
        fields["customer_id"] = None
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_operation_requires_at_least_one_line(self):
        fields = self.valid_operation()
        fields["items"] = []
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_operation_rejects_unknown_fields(self):
        fields = self.valid_operation()
        fields["total_amount"] = 1
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_operation_rejects_naive_datetimes(self):
        fields = self.valid_operation()
        fields["occurred_at"] = "2026-12-05T09:00:00"
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_operation_rejects_negative_price(self):
        fields = self.valid_operation()
        fields["items"][0]["unit_price"] = -1
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_operation_rejects_nested_attributes(self):
        fields = self.valid_operation()
        fields["items"][0]["attributes"] = {"sizes": ["S", "M"]}
        with self.assertRaises(CommerceError):
            self.service._validate_operation(fields, "XAF")

    def test_reader_cannot_create_operation(self):
        service = OriaCommerceOperationsService(
            FakeClient(),
            commerce_service=FakeCommerce("reader"),
        )
        with self.assertRaises(CommerceError) as raised:
            service.create_operation(USER_ID, BUSINESS_ID, self.valid_operation())
        self.assertEqual(raised.exception.status_code, 403)

    def test_confirmed_payment_creates_pdf_and_secure_customer_link(self):
        client = FakeClient()
        service = OriaCommerceOperationsService(client, commerce_service=FakeCommerce())
        result = service.confirm_payment(USER_ID, BUSINESS_ID, PAYMENT_ID)
        self.assertEqual(result["status"], "confirmed")
        self.assertIn("/commerce/public/documents/", result["document_access_url"])
        self.assertTrue(client.storage.uploads)
        path, payload, options = client.storage.uploads[0]
        self.assertEqual(path, f"{BUSINESS_ID}/{DOCUMENT_ID}/{DOCUMENT_ID}.pdf")
        self.assertTrue(payload.startswith(b"%PDF"))
        self.assertEqual(options["content-type"], "application/pdf")
        names = [name for name, _ in client.calls]
        self.assertIn("oria_commerce_payment_confirm_v1", names)
        self.assertIn("oria_commerce_document_mark_ready_v1", names)
        confirm_params = next(params for name, params in client.calls if name == "oria_commerce_payment_confirm_v1")
        self.assertEqual(len(confirm_params["p_access_token_sha256"]), 64)
        self.assertNotIn(confirm_params["p_access_token_sha256"], result["document_access_url"])

    def test_receipt_pdf_is_a_real_pdf(self):
        result = build_receipt_pdf({
            "document_number": "REC-261205-000001",
            "balance_due": 90000,
            "business": {"name": "Atelier de test"},
            "customer": {"display_name": "Jean Mba"},
            "operation": {
                "reference": "OP-2612-ABCDEFGH",
                "title": "Réparation",
                "operation_type": "service",
                "total_amount": 120000,
                "currency": "XAF",
            },
            "payment": {
                "amount": 30000,
                "currency": "XAF",
                "payment_method": "cash",
                "confirmed_at": "2026-12-05T10:00:00+00:00",
            },
        })
        self.assertTrue(result.startswith(b"%PDF"))
        self.assertGreater(len(result), 800)


if __name__ == "__main__":
    unittest.main()
