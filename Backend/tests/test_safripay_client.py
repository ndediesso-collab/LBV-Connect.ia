from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import unittest
from pathlib import Path

import httpx

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.safripay_client import SafriPayClient, SafriPayError


class SafriPayClientTests(unittest.TestCase):
    def make_client(self, handler, **kwargs):
        transport = httpx.MockTransport(handler)
        return SafriPayClient(
            api_key="chk_test_key",
            api_secret="chk_test_secret",
            webhook_secret="test-webhook-secret",
            base_url="https://safripay.me/api/v1",
            transport=transport,
            **kwargs,
        )

    def test_create_checkout_order_uses_checkout_headers_and_expected_payload(self):
        def handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/checkout/orders")
            self.assertEqual(request.headers["X-Api-Key"], "chk_test_key")
            self.assertEqual(request.headers["X-Api-Secret"], "chk_test_secret")
            body = json.loads(request.content)
            self.assertEqual(body["amount"], 3500)
            self.assertEqual(body["currency"], "XAF")
            self.assertEqual(body["client_order_id"], "d5dbed54-67b3-4b0c-b212-04b7e7c99901")
            self.assertEqual(body["customer_name"], "Client ORIA")
            self.assertEqual(body["customer_mobile"], "+24107000000")
            self.assertEqual(body["note"], "ORIA TICKET - Concert")
            self.assertEqual(body["redirect_url"], "https://tickets.example.ga/e/concert")
            return httpx.Response(201, json={
                "success": True,
                "data": {
                    "order_id": "ORD-ABC123",
                    "client_order_id": "d5dbed54-67b3-4b0c-b212-04b7e7c99901",
                    "amount": "3500.00",
                    "currency": "XAF",
                    "status": "pending",
                    "payment_url": "https://safripay.me/pay/ORD-ABC123",
                },
            })

        client = self.make_client(handler)
        result = client.create_checkout_order(
            amount=3500,
            currency="XAF",
            client_order_id="d5dbed54-67b3-4b0c-b212-04b7e7c99901",
            customer_name="Client ORIA",
            customer_mobile="+24107000000",
            note="ORIA TICKET - Concert",
            redirect_url="https://tickets.example.ga/e/concert",
        )
        self.assertEqual(result["order_id"], "ORD-ABC123")
        self.assertEqual(result["payment_url"], "https://safripay.me/pay/ORD-ABC123")

    def test_get_checkout_order_uses_documented_status_endpoint(self):
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/api/v1/checkout/orders/ORD-ABC123")
            return httpx.Response(200, json={
                "success": True,
                "data": {"order_id": "ORD-ABC123", "status": "paid", "amount": "3500.00", "currency": "XAF"},
            })

        result = self.make_client(handler).get_checkout_order("ORD-ABC123")
        self.assertEqual(result["status"], "paid")

    def test_webhook_signature_checks_hmac_and_timestamp_window(self):
        raw = b'{"event":"order.paid","data":{"order_id":"ORD-ABC123"}}'
        timestamp = "1798467000"
        digest = hmac.new(
            b"test-webhook-secret",
            timestamp.encode() + b"." + raw,
            hashlib.sha256,
        ).hexdigest()
        client = self.make_client(lambda request: self.fail("No API request expected"))
        header = "t=" + timestamp + ",v1=" + digest
        self.assertTrue(client.verify_webhook_signature(raw_body=raw, signature_header=header, now=1798467000))
        self.assertFalse(client.verify_webhook_signature(raw_body=raw, signature_header=header, now=1798468000))
        self.assertFalse(client.verify_webhook_signature(raw_body=raw, signature_header="t=" + timestamp + ",v1=" + ("0" * 64), now=1798467000))

    def test_amount_parser_rejects_fractional_xaf(self):
        self.assertEqual(SafriPayClient.amount_to_xaf("3500.00"), 3500)
        with self.assertRaises(SafriPayError):
            SafriPayClient.amount_to_xaf("3500.25")

    def test_rejects_non_safripay_payment_url(self):
        client = self.make_client(lambda request: httpx.Response(200, json={
            "success": True,
            "data": {
                "order_id": "ORD-ABC123",
                "client_order_id": "d5dbed54-67b3-4b0c-b212-04b7e7c99901",
                "payment_url": "https://evil.example/pay/ORD-ABC123",
            },
        }))
        with self.assertRaises(SafriPayError):
            client.create_checkout_order(
                amount=3500,
                currency="XAF",
                client_order_id="d5dbed54-67b3-4b0c-b212-04b7e7c99901",
                customer_name="Client ORIA",
                customer_mobile="+24107000000",
                note="Billet",
            )

    def test_missing_checkout_credentials_or_webhook_secret_fail_closed(self):
        missing_key = SafriPayClient(api_key="", api_secret="", webhook_secret="secret")
        with self.assertRaises(SafriPayError):
            missing_key.ensure_ready()
        missing_webhook = SafriPayClient(api_key="key", api_secret="secret", webhook_secret="")
        with self.assertRaises(SafriPayError):
            missing_webhook.ensure_ready()


if __name__ == "__main__":
    unittest.main()
