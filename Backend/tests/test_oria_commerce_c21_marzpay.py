"""Offline contract tests for the MarzPay HTTP client."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.services.marzpay_service import MarzPayClient, MarzPayError


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class MarzPayClientTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "MARZPAY_API_KEY": "test-api-key",
            "MARZPAY_API_SECRET": "test-api-secret",
            "MARZPAY_WEBHOOK_SECRET": "test-webhook-secret",
            "MARZPAY_CALLBACK_URL": "https://tickets.example.test/public/commerce/marzpay/webhook",
            "MARZPAY_TIMEOUT_SECONDS": "12",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = MarzPayClient()

    def test_collect_money_uses_basic_auth_and_gabon_payload(self):
        reference = str(uuid4())
        transaction_uuid = str(uuid4())
        response = FakeResponse({
            "status": "success",
            "data": {
                "transaction": {
                    "uuid": transaction_uuid,
                    "reference": reference,
                    "status": "pending",
                },
                "collection": {
                    "amount": {"raw": 2500, "currency": "XAF"},
                    "phone_number": "+24106000000",
                    "provider": "airtel",
                    "mode": "sandbox",
                },
            },
        })
        with patch("app.services.marzpay_service.requests.post", return_value=response) as post:
            result = self.client.collect_money(
                amount=2500,
                phone_number="+24106000000",
                reference=reference,
                order_id="order-id",
                order_reference="EVT-ABCD123456",
                event_title="Test event",
            )

        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://wallet.wearemarz.com/api/v1/collect-money")
        self.assertEqual(kwargs["json"]["country"], "GA")
        self.assertEqual(kwargs["json"]["amount"], 2500)
        self.assertEqual(kwargs["json"]["phone_number"], "+24106000000")
        self.assertEqual(kwargs["json"]["reference"], reference)
        self.assertEqual(kwargs["json"]["callback_url"], self.client.callback_url)
        auth = kwargs["headers"]["Authorization"]
        decoded = base64.b64decode(auth.removeprefix("Basic ")).decode("utf-8")
        self.assertEqual(decoded, "test-api-key:test-api-secret")
        self.assertEqual(result["transaction"]["uuid"], transaction_uuid)
        self.assertEqual(result["mode"], "sandbox")

    def test_collect_money_rejects_non_gabon_phone_and_low_amount(self):
        reference = str(uuid4())
        with self.assertRaises(MarzPayError) as phone_error:
            self.client.collect_money(
                amount=2500, phone_number="+23760000000", reference=reference,
                order_id="order", order_reference="EVT-TEST123456", event_title="Test",
            )
        self.assertEqual(phone_error.exception.code, "MARZPAY_INVALID_PHONE")

        with self.assertRaises(MarzPayError) as amount_error:
            self.client.collect_money(
                amount=50, phone_number="+24106000000", reference=reference,
                order_id="order", order_reference="EVT-TEST123456", event_title="Test",
            )
        self.assertEqual(amount_error.exception.code, "MARZPAY_AMOUNT_TOO_LOW")

    def test_collect_money_rejects_mismatched_reference(self):
        response = FakeResponse({
            "status": "success",
            "data": {
                "transaction": {"uuid": str(uuid4()), "reference": str(uuid4()), "status": "pending"},
                "collection": {"amount": {"raw": 2500, "currency": "XAF"}},
            },
        })
        with patch("app.services.marzpay_service.requests.post", return_value=response):
            with self.assertRaises(MarzPayError) as error:
                self.client.collect_money(
                    amount=2500, phone_number="+24106000000", reference=str(uuid4()),
                    order_id="order", order_reference="EVT-TEST123456", event_title="Test",
                )
        self.assertEqual(error.exception.code, "MARZPAY_REFERENCE_MISMATCH")

    def test_webhook_signature_is_bound_to_timestamp_and_raw_body(self):
        timestamp = "2026-12-28T12:00:00Z"
        body = b'{"event_type":"collection.completed"}'
        digest = hmac.new(
            b"test-webhook-secret",
            timestamp.encode("utf-8") + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        signature = "v1=" + digest

        self.assertTrue(self.client.verify_webhook(
            raw_body=body, timestamp=timestamp, signature=signature,
        ))
        # The dashboard sends a composite signature header with both t= and v1=.
        composite_signature = f"t=1735387200,v1={digest}"
        self.assertTrue(self.client.verify_webhook(
            raw_body=body, timestamp=timestamp, signature=composite_signature,
        ))
        self.assertFalse(self.client.verify_webhook(
            raw_body=body + b" ", timestamp=timestamp, signature=signature,
        ))
        self.assertFalse(self.client.verify_webhook(
            raw_body=body, timestamp="2026-12-28T12:00:01Z", signature=signature,
        ))

    def test_reference_reconciliation_finds_exact_transaction(self):
        reference = str(uuid4())
        transaction_uuid = str(uuid4())
        response = FakeResponse({
            "status": "success",
            "data": [{
                "uuid": transaction_uuid,
                "reference": reference,
                "status": "processing",
                "phone_number": "+24106000000",
                "amount": {"raw": 2500, "currency": "XAF"},
            }],
        })
        with patch("app.services.marzpay_service.requests.get", return_value=response) as get:
            envelope = self.client.find_transaction_by_reference(reference)
        self.assertEqual(envelope["transaction"]["uuid"], transaction_uuid)
        self.assertEqual(get.call_args.kwargs["params"]["reference"], reference)

    def test_provider_error_does_not_expose_authorization_details(self):
        response = FakeResponse({
            "status": "error",
            "error_code": "SERVICE_NOT_SUBSCRIBED",
            "message": "Collection service is not subscribed for this market.",
        }, status_code=403)
        with patch("app.services.marzpay_service.requests.post", return_value=response):
            with self.assertRaises(MarzPayError) as error:
                self.client.collect_money(
                    amount=2500, phone_number="+24106000000", reference=str(uuid4()),
                    order_id="order", order_reference="EVT-TEST123456", event_title="Test",
                )
        self.assertEqual(error.exception.code, "SERVICE_NOT_SUBSCRIBED")
        self.assertNotIn("test-api-secret", str(error.exception))


if __name__ == "__main__":
    unittest.main()
