"""Offline tests for the MarzPay transport and webhook verification."""
from __future__ import annotations

import hashlib
import hmac
import json
import sys
import types
import unittest
from pathlib import Path
from uuid import uuid4

import httpx

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.marzpay_client import MarzPayClient, MarzPayError  # noqa: E402


class MarzPayClientTests(unittest.TestCase):
    def make_client(self, handler, **kwargs):
        transport = httpx.MockTransport(handler)
        return MarzPayClient(
            api_key="test-key",
            api_secret="test-secret",
            webhook_secret="test-webhook-secret",
            transport=transport,
            **kwargs,
        )

    def test_collection_quote_uses_gabon_airtel_and_returns_provider_fee(self):
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/api/v1/collect-money/charges")
            self.assertEqual(request.url.params["amount"], "3000")
            self.assertEqual(request.url.params["country"], "GA")
            self.assertEqual(request.url.params["phone_number"], "+24107000000")
            self.assertTrue(request.headers["Authorization"].startswith("Basic "))
            return httpx.Response(200, json={
                "status": "success",
                "data": {"amount": {"raw": 3000}, "charge": {"raw": 90}, "provider": "Airtel"},
            })
        client = self.make_client(handler)
        data = client.quote_collection_charge(3000, "+24107000000")
        self.assertEqual(data["charge"]["raw"], 90)

    def test_collection_total_for_net_uses_provider_quote_until_net_matches_ticket_total(self):
        calls = []
        def handler(request):
            amount = int(request.url.params["amount"])
            calls.append(amount)
            fee = 93 if amount >= 3090 else 90
            return httpx.Response(200, json={
                "status": "success",
                "data": {"amount": {"raw": amount}, "charge": {"raw": fee}},
            })
        client = self.make_client(handler)
        quote = client.collection_total_for_net(3000, "+24107000000")
        self.assertEqual(quote["checkout_amount"], 3093)
        self.assertEqual(quote["customer_fee_amount"], 93)
        self.assertEqual(quote["provider_fee_quote"], 93)
        self.assertEqual(calls[-1] - quote["provider_fee_quote"], 3000)

    def test_collection_request_is_idempotent_and_contains_marketplace_metadata(self):
        reference = str(uuid4())
        def handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/collect-money")
            body = json.loads(request.content)
            self.assertEqual(body["country"], "GA")
            self.assertEqual(body["phone_number"], "+24107000000")
            self.assertEqual(body["reference"], reference)
            self.assertEqual(body["metadata"], [{"order_id": "order-123"}])
            return httpx.Response(201, json={
                "status": "success",
                "data": {"transaction": {"uuid": str(uuid4()), "reference": reference, "status": "processing"}},
            })
        client = self.make_client(handler)
        result = client.start_collection(
            amount=3093,
            phone_number="+24107000000",
            reference=reference,
            description="Billet OUT OF LINE",
            callback_url="https://tickets.example.test/public/commerce/webhooks/marzpay",
            metadata=[{"order_id": "order-123"}],
        )
        self.assertEqual(result["transaction"]["status"], "processing")

    def test_moov_checkout_method_is_rejected_before_provider_call(self):
        from app.services.oria_commerce_service import CommerceError
        from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService

        service = OriaCommerceTicketingService(None)
        with self.assertRaises(CommerceError):
            service.create_public_order_marzpay("event-test", {"payment_method": "moov_money"})

        client = self.make_client(lambda request: self.fail("Invalid phone must be rejected locally"))
        with self.assertRaises(MarzPayError):
            client.quote_collection_charge(3000, "06000000")

    def test_payout_charge_quote_returns_amount_fee_and_total_deduction(self):
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/api/v1/send-money/charges")
            self.assertEqual(request.url.params["amount"], "1000")
            self.assertEqual(request.url.params["country"], "GA")
            self.assertEqual(request.url.params["phone_number"], "+24107000000")
            return httpx.Response(200, json={
                "status": "success",
                "data": {
                    "amount": {"raw": 1000},
                    "charge": {"raw": 20},
                    "total_deduction": {"raw": 1020},
                    "country": "GA",
                    "provider": "Airtel",
                },
            })
        client = self.make_client(handler, payout_enabled=True)
        quote = client.quote_send_money_charge(1000, "+24107000000")
        self.assertEqual(quote["amount"]["raw"], 1000)
        self.assertEqual(quote["charge"]["raw"], 20)
        self.assertEqual(quote["total_deduction"]["raw"], 1020)

    def test_payout_is_locked_until_explicitly_enabled(self):
        client = self.make_client(lambda request: self.fail("No provider request should be made"), payout_enabled=False)
        with self.assertRaises(MarzPayError):
            client.send_money(
                amount=2750,
                phone_number="+24107000000",
                reference=str(uuid4()),
                description="Reversement organisateur",
                callback_url="https://tickets.example.test/webhook",
            )

    def test_payout_request_uses_new_recipient_phone_and_gabon_country(self):
        reference = str(uuid4())
        def handler(request):
            self.assertEqual(request.url.path, "/api/v1/send-money")
            self.assertTrue(request.headers["Content-Type"].startswith("application/json"))
            body = json.loads(request.content)
            self.assertEqual(body["amount"], 2750)
            self.assertEqual(body["phone_number"], "+24107000000")
            self.assertEqual(body["country"], "GA")
            self.assertEqual(body["reference"], reference)
            self.assertEqual(body["metadata"], [{"payout_request_id": "payout-123"}])
            return httpx.Response(201, json={
                "status": "success",
                "data": {
                    "transaction": {"uuid": str(uuid4()), "reference": reference, "status": "processing"},
                    "withdrawal": {"amount": {"raw": 2750}, "phone_number": "+24107000000", "provider": "airtel"},
                },
            })
        client = self.make_client(handler, payout_enabled=True)
        result = client.send_money(
            amount=2750,
            phone_number="+24107000000",
            reference=reference,
            description="Reversement organisateur",
            callback_url="https://tickets.example.test/webhook",
            metadata=[{"payout_request_id": "payout-123"}],
        )
        self.assertIn("transaction", result)

    def test_webhook_signature_uses_timestamp_dot_raw_body_and_constant_time_comparison(self):
        raw = b'{"event_type":"collection.completed","transaction":{"status":"completed"}}'
        timestamp = "1798467000"
        digest = hmac.new(
            b"test-webhook-secret",
            timestamp.encode() + b"." + raw,
            hashlib.sha256,
        ).hexdigest()
        client = self.make_client(lambda request: self.fail("No provider request should be made"))
        self.assertTrue(client.verify_webhook_signature(
            raw_body=raw, timestamp=timestamp, signature_header="v1=" + digest,
        ))
        self.assertFalse(client.verify_webhook_signature(
            raw_body=raw, timestamp=timestamp, signature_header="v1=" + ("0" * 64),
        ))
        self.assertFalse(client.verify_webhook_signature(
            raw_body=raw, timestamp=None, signature_header="v1=" + digest,
        ))

    def test_missing_credentials_fail_closed(self):
        client = MarzPayClient(api_key="", api_secret="")
        with self.assertRaises(MarzPayError):
            client.quote_collection_charge(3000, "+24107000000")


if __name__ == "__main__":
    unittest.main()
