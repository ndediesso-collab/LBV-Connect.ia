from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.services.oria_commerce_document_delivery_service import OriaCommerceDocumentDeliveryService


USER_ID = "11111111-1111-4111-8111-111111111111"
BUSINESS_ID = "22222222-2222-4222-8222-222222222222"
DOCUMENT_ID = "33333333-3333-4333-8333-333333333333"


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeRpc:
    def __init__(self, client, name, params):
        self.client = client
        self.name = name
        self.params = params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        if self.name == "oria_commerce_document_email_delivery_claim_v1":
            return FakeResponse(self.client.claim)
        return FakeResponse({
            "status": "sent" if self.client.last_success else "failed",
            "attempt_count": 1,
        })


class FakeClient:
    def __init__(self, claim=None):
        self.calls = []
        self.claim = claim or {
            "status": "claimed",
            "recipient_email": "jean.mba@example.test",
            "business_name": "Atelier de Jean",
            "customer_name": "Jean Mba",
            "document_number": "REC-261205-000001",
            "document_title": "Reçu de paiement",
            "document_amount": 30000,
            "currency": "XAF",
            "operation_reference": "OP-2612-ABCDEFGH",
            "operation_title": "Prestation",
            "payment_method": "airtel_money",
            "payment_reference": "AM-123456",
            "confirmed_at": "2026-12-05T10:00:00+00:00",
        }
        self.last_success = False

    def rpc(self, name, params):
        if name == "oria_commerce_document_email_delivery_finish_v1":
            self.last_success = bool(params["p_success"])
        return FakeRpc(self, name, params)


class FakeOperationsService:
    def __init__(self):
        self.calls = []

    def get_document_pdf(self, user_id, business_id, document_id):
        self.calls.append((user_id, business_id, document_id))
        return b"%PDF-receipt", "REC-261205-000001"


class OriaCommerceDocumentDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.operations = FakeOperationsService()
        self.service = OriaCommerceDocumentDeliveryService(
            self.client,
            operations_service=self.operations,
        )

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "receipts@example.test",
        "ORIA_COMMERCE_EMAIL_FROM_NAME": "ORIA Activité",
    }, clear=False)
    @patch("app.services.oria_commerce_document_delivery_service.requests.post")
    def test_receipt_email_attaches_pdf_and_uses_commerce_credentials(self, post):
        post.return_value.status_code = 201
        result = self.service.send_receipt_email(USER_ID, BUSINESS_ID, DOCUMENT_ID)

        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["recipient"], "jean.mba@example.test")
        self.assertEqual(self.operations.calls, [(USER_ID, BUSINESS_ID, DOCUMENT_ID)])

        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(kwargs["headers"]["api-key"], "commerce-brevo-key")
        self.assertEqual(kwargs["json"]["sender"]["email"], "receipts@example.test")
        self.assertEqual(kwargs["json"]["to"][0]["email"], "jean.mba@example.test")
        self.assertEqual(
            kwargs["json"]["attachment"][0]["name"],
            "REC-261205-000001.pdf",
        )

        finish_name, finish_params = self.client.calls[-1]
        self.assertEqual(finish_name, "oria_commerce_document_email_delivery_finish_v1")
        self.assertTrue(finish_params["p_success"])
        self.assertEqual(finish_params["p_document_id"], DOCUMENT_ID)

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_commerce_credentials_does_not_claim_delivery(self):
        result = self.service.send_receipt_email(USER_ID, BUSINESS_ID, DOCUMENT_ID)
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.operations.calls, [])

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "receipts@example.test",
    }, clear=False)
    @patch("app.services.oria_commerce_document_delivery_service.requests.post")
    def test_brevo_failure_marks_receipt_email_for_retry(self, post):
        post.return_value.status_code = 429
        post.return_value.json.return_value = {"message": "rate limit"}
        result = self.service.send_receipt_email(USER_ID, BUSINESS_ID, DOCUMENT_ID)
        self.assertEqual(result["status"], "failed")
        finish_name, finish_params = self.client.calls[-1]
        self.assertEqual(finish_name, "oria_commerce_document_email_delivery_finish_v1")
        self.assertFalse(finish_params["p_success"])
        self.assertIn("Brevo", finish_params["p_error"])

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "receipts@example.test",
    }, clear=False)
    def test_missing_customer_email_is_reported_without_pdf_generation(self):
        self.client.claim = {"status": "no_recipient"}
        result = self.service.send_receipt_email(USER_ID, BUSINESS_ID, DOCUMENT_ID)
        self.assertEqual(result["status"], "no_recipient")
        self.assertEqual(self.operations.calls, [])
        self.assertEqual(len(self.client.calls), 1)

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "receipts@example.test",
    }, clear=False)
    def test_sent_receipt_is_idempotent(self):
        self.client.claim = {"status": "already_sent", "recipient_email": "jean.mba@example.test"}
        result = self.service.send_receipt_email(USER_ID, BUSINESS_ID, DOCUMENT_ID)
        self.assertEqual(result["status"], "already_sent")
        self.assertEqual(self.operations.calls, [])
        self.assertEqual(len(self.client.calls), 1)


if __name__ == "__main__":
    unittest.main()
