from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.services.oria_commerce_ticket_delivery_service import OriaCommerceTicketDeliveryService


USER_ID = "11111111-1111-4111-8111-111111111111"
EVENT_ID = "22222222-2222-4222-8222-222222222222"
ORDER_ID = "33333333-3333-4333-8333-333333333333"
BUSINESS_ID = "44444444-4444-4444-8444-444444444444"
OPERATION_ID = "55555555-5555-4555-8555-555555555555"
PAYMENT_ID = "66666666-6666-4666-8666-666666666666"
DOCUMENT_ID = "77777777-7777-4777-8777-777777777777"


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
        if self.name == "oria_commerce_ticket_email_delivery_claim_v1":
            return FakeResponse(self.client.claim)
        return FakeResponse({"status": "sent" if self.client.last_success else "failed"})


class FakeClient:
    def __init__(self, claim=None):
        self.calls = []
        self.claim = claim or {
            "status": "claimed",
            "recipient_email": "jean.mba@example.test",
            "buyer_name": "Jean Mba",
            "order_reference": "EVT-C15-0001",
            "event_title": "After School Party",
            "event_venue": "Libreville",
            "total_amount": 24000,
            "currency": "XAF",
            "business_id": BUSINESS_ID,
            "operation_id": OPERATION_ID,
            "payment_id": PAYMENT_ID,
        }
        self.last_success = False

    def rpc(self, name, params):
        if name == "oria_commerce_ticket_email_delivery_finish_v1":
            self.last_success = bool(params["p_success"])
        return FakeRpc(self, name, params)


class FakeTicketingService:
    def __init__(self):
        self.calls = []

    def get_order_for_manager(self, user_id, event_id, order_id):
        self.calls.append((user_id, event_id, order_id))
        return {
            "order": {
                "id": order_id,
                "payment_status": "paid",
                "source": "manual",
                "buyer_name": "Jean Mba",
                "buyer_email": "jean.mba@example.test",
                "reference": "EVT-C15-0001",
                "total_amount": 24000,
                "currency": "XAF",
            },
            "event": {"title": "After School Party"},
            "ticket_type": {"name": "Standard"},
            "tickets": [{"ticket_code": "TKT-C15", "qr_token": "00000000-0000-4000-8000-000000000001"}],
        }


class FakeOperationsService:
    def __init__(self, include_receipt=True):
        self.calls = []
        self.include_receipt = include_receipt

    def list_documents(self, user_id, business_id, operation_id):
        self.calls.append(("list_documents", user_id, business_id, operation_id))
        if not self.include_receipt:
            return []
        return [{
            "id": DOCUMENT_ID,
            "payment_id": PAYMENT_ID,
            "document_type": "receipt",
            "document_number": "REC-261205-000001",
            "status": "ready",
        }]

    def get_document_pdf(self, user_id, business_id, document_id):
        self.calls.append(("get_document_pdf", user_id, business_id, document_id))
        return b"%PDF-receipt", "REC-261205-000001"


class OriaCommerceTicketDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.ticketing = FakeTicketingService()
        self.operations = FakeOperationsService()
        self.service = OriaCommerceTicketDeliveryService(
            self.client,
            ticketing_service=self.ticketing,
            operations_service=self.operations,
        )

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "tickets@example.test",
        "ORIA_COMMERCE_EMAIL_FROM_NAME": "ORIA Activité",
    }, clear=False)
    @patch("app.services.oria_commerce_ticket_delivery_service.build_ticket_pdf")
    @patch("app.services.oria_commerce_ticket_delivery_service.requests.post")
    def test_confirmed_order_sends_ticket_and_receipt_with_commerce_credentials(
        self, post, build_ticket_pdf_mock
    ):
        post.return_value.status_code = 201
        post.return_value.json.return_value = {"messageId": "brevo-123"}
        build_ticket_pdf_mock.return_value = (b"%PDF-ticket", "ticket.pdf")

        result = self.service.send_paid_order_email(USER_ID, EVENT_ID, ORDER_ID)

        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["recipient"], "jean.mba@example.test")
        self.assertIn("tickets.pdf", result["attachments"])
        self.assertIn("receipt.pdf", result["attachments"])

        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(kwargs["headers"]["api-key"], "commerce-brevo-key")
        self.assertEqual(kwargs["json"]["sender"]["email"], "tickets@example.test")
        attachment_names = [item["name"] for item in kwargs["json"]["attachment"]]
        self.assertEqual(attachment_names, ["ticket.pdf", "REC-261205-000001.pdf"])

        finish_name, finish_params = self.client.calls[-1]
        self.assertEqual(finish_name, "oria_commerce_ticket_email_delivery_finish_v1")
        self.assertTrue(finish_params["p_success"])
        self.assertEqual(finish_params["p_order_id"], ORDER_ID)

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_commerce_brevo_configuration_does_not_claim_delivery(self):
        result = self.service.send_paid_order_email(USER_ID, EVENT_ID, ORDER_ID)
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.ticketing.calls, [])

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "tickets@example.test",
    }, clear=False)
    @patch("app.services.oria_commerce_ticket_delivery_service.build_ticket_pdf")
    @patch("app.services.oria_commerce_ticket_delivery_service.requests.post")
    def test_brevo_failure_marks_email_for_retry(self, post, build_ticket_pdf_mock):
        post.return_value.status_code = 429
        post.return_value.json.return_value = {"message": "rate limit"}
        build_ticket_pdf_mock.return_value = (b"%PDF-ticket", "ticket.pdf")

        result = self.service.send_paid_order_email(USER_ID, EVENT_ID, ORDER_ID)

        self.assertEqual(result["status"], "failed")
        finish_name, finish_params = self.client.calls[-1]
        self.assertEqual(finish_name, "oria_commerce_ticket_email_delivery_finish_v1")
        self.assertFalse(finish_params["p_success"])
        self.assertIn("Brevo", finish_params["p_error"])

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "tickets@example.test",
    }, clear=False)
    def test_already_sent_delivery_is_idempotent(self):
        self.client.claim = {"status": "already_sent"}
        result = self.service.send_paid_order_email(USER_ID, EVENT_ID, ORDER_ID)
        self.assertEqual(result["status"], "already_sent")
        self.assertEqual(self.ticketing.calls, [])
        self.assertEqual(len(self.client.calls), 1)

    @patch.dict(os.environ, {
        "ORIA_COMMERCE_BREVO_API_KEY": "commerce-brevo-key",
        "ORIA_COMMERCE_EMAIL_FROM": "tickets@example.test",
    }, clear=False)
    @patch("app.services.oria_commerce_ticket_delivery_service.requests.post")
    def test_ticket_email_without_receipt_still_sends_ticket(self, post):
        self.operations = FakeOperationsService(include_receipt=False)
        self.service = OriaCommerceTicketDeliveryService(
            self.client, ticketing_service=self.ticketing, operations_service=self.operations
        )
        post.return_value.status_code = 201
        with patch("app.services.oria_commerce_ticket_delivery_service.build_ticket_pdf", return_value=(b"%PDF-ticket", "ticket.pdf")):
            result = self.service.send_paid_order_email(USER_ID, EVENT_ID, ORDER_ID)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["attachments"], ["tickets.pdf"])
        self.assertEqual(len(post.call_args.kwargs["json"]["attachment"]), 1)


if __name__ == "__main__":
    unittest.main()
