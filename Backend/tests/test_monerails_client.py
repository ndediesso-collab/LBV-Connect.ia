"""Offline regression tests for the Monerails REST client used by ORIA TICKET."""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
import sys
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.monerails_client import MonerailsClient, MonerailsError


class MonerailsClientTests(unittest.TestCase):
    def make_client(self, handler):
        transport = httpx.MockTransport(handler)
        http_client = httpx.Client(transport=transport)
        return MonerailsClient(api_key="mr_test_unit", http_client=http_client), http_client

    def test_gabon_phone_normalization(self):
        self.assertEqual(MonerailsClient.normalize_phone("+241 07 12 34 56"), "24107123456")
        self.assertEqual(MonerailsClient.normalize_phone("07123456"), "24107123456")
        with self.assertRaises(MonerailsError):
            MonerailsClient.normalize_phone("12345")

    def test_collection_sends_xaf_gabon_and_operator(self):
        seen = {}

        def handler(request):
            seen["authorization"] = request.headers["Authorization"]
            seen["body"] = json.loads(request.content)
            return httpx.Response(201, json={
                "id": "a7de3c92-f9fb-4ca1-9175-b40b7cce5ee2",
                "object": "collection",
                "status": "pending",
            })

        client, http_client = self.make_client(handler)
        try:
            result = client.create_collection(
                amount=3109,
                phone="+24107123456",
                customer_name="Acheteur Test",
                operator="airtel_money",
                client_reference="oria-order-0001",
                description="Billet ORIA TICKET",
                metadata={"order_id": "order-0001"},
            )
        finally:
            http_client.close()

        self.assertEqual(result["status"], "pending")
        self.assertEqual(seen["authorization"], "Bearer mr_test_unit")
        self.assertEqual(seen["body"]["currency"], "XAF")
        self.assertEqual(seen["body"]["country"], "GA")
        self.assertEqual(seen["body"]["operator"], "AIRTEL")
        self.assertEqual(seen["body"]["phone"], "24107123456")
        self.assertEqual(seen["body"]["amount"], 3109)

    def test_payout_sends_explicit_beneficiary_and_moov(self):
        seen = {}

        def handler(request):
            seen["body"] = json.loads(request.content)
            seen["idempotency_key"] = request.headers.get("Idempotency-Key")
            return httpx.Response(201, json={
                "id": "8f6c8e9b-4d6a-4d72-9a32-cb560fe9cb14",
                "object": "payout",
                "status": "pending",
                "amount": 2696,
                "fee": 54,
            })

        client, http_client = self.make_client(handler)
        try:
            result = client.create_payout(
                amount=2696,
                recipient_name="Organisateur Test",
                phone="+24107123456",
                operator="moov_money",
                client_reference="oria-payout-0001",
                description="Reversement ORIA TICKET",
            )
        finally:
            http_client.close()

        self.assertEqual(result["status"], "pending")
        self.assertEqual(seen["body"]["currency"], "XAF")
        self.assertEqual(seen["body"]["recipient"]["type"], "mobile_money")
        self.assertEqual(seen["body"]["recipient"]["name"], "Organisateur Test")
        self.assertEqual(seen["body"]["recipient"]["operator"], "MOOV")
        self.assertEqual(seen["body"]["recipient"]["country"], "GA")
        self.assertEqual(seen["body"]["recipient"]["phone"], "24107123456")
        self.assertEqual(seen["idempotency_key"], "oria-payout-0001")

    def test_authorize_uses_documented_otp_field(self):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "a7de3c92-f9fb-4ca1-9175-b40b7cce5ee2",
                "object": "collection",
                "status": "processing",
            })

        client, http_client = self.make_client(handler)
        try:
            client.authorize_collection(
                "a7de3c92-f9fb-4ca1-9175-b40b7cce5ee2", "482913"
            )
        finally:
            http_client.close()

        self.assertTrue(seen["url"].endswith("/collections/a7de3c92-f9fb-4ca1-9175-b40b7cce5ee2/authorize"))
        self.assertEqual(seen["body"], {"otp": "482913"})

    def test_webhook_signature_uses_raw_body_and_timestamp(self):
        secret = "whsec_test_secret"
        timestamp = "1798617600"
        raw_body = b'{"type":"collection.succeeded","data":{"object":{}}}'
        signed_payload = timestamp.encode("ascii") + b"." + raw_body
        digest = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
        header = f"t={timestamp},v1={digest}"

        self.assertTrue(
            MonerailsClient.verify_webhook_signature(
                raw_body, header, secret, now=float(timestamp)
            )
        )
        self.assertFalse(
            MonerailsClient.verify_webhook_signature(
                raw_body + b" ", header, secret, now=float(timestamp)
            )
        )


if __name__ == "__main__":
    unittest.main()
