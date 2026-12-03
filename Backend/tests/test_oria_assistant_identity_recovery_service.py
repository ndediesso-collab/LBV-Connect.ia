from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services import oria_assistant_identity_service as service


class TestOriaAssistantIdentityRecoveryService(unittest.TestCase):
    def setUp(self):
        self.assistant = {
            "id": "11111111-1111-1111-1111-111111111111",
            "commerce_business_id": "22222222-2222-2222-2222-222222222222",
        }

    def test_generated_code_has_expected_entropy_and_grouping(self):
        code = service._new_code()
        self.assertEqual(len(code), service.RECOVERY_CODE_LENGTH)
        self.assertTrue(all(char in service.RECOVERY_ALPHABET for char in code))
        self.assertEqual(len(service._code_hash(code)), 64)

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_create_returns_raw_code_only_to_trusted_session(self, ensure_customer, rpc):
        rpc.return_value = {
            "challenge_id": "33333333-3333-3333-3333-333333333333",
            "expires_at": "2026-12-03T12:15:00+01:00",
            "customer_id": "44444444-4444-4444-4444-444444444444",
            "display_name": "Jean-Pierre",
        }
        result = service.create_recovery_challenge(self.assistant, "55555555-5555-5555-5555-555555555555", "v" * 64)
        ensure_customer.assert_called_once()
        rpc.assert_called_once()
        payload = rpc.call_args.args[1]
        self.assertEqual(len(result["recovery_code"].replace("-", "")), service.RECOVERY_CODE_LENGTH)
        self.assertNotIn(result["recovery_code"].replace("-", ""), str(payload))
        self.assertEqual(payload["p_code_hash"], hashlib.sha256(result["recovery_code"].replace("-", "").encode("ascii")).hexdigest())

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_verify_uses_normalized_code_and_returns_customer(self, ensure_customer, rpc):
        rpc.return_value = {
            "success": True,
            "customer_id": "44444444-4444-4444-4444-444444444444",
            "display_name": "Jean-Pierre",
            "identity_recovered_at": "2026-12-03T12:15:00+01:00",
        }
        result = service.verify_recovery_challenge(
            self.assistant,
            "55555555-5555-5555-5555-555555555555",
            "v" * 64,
            "33333333-3333-3333-3333-333333333333",
            "BCDF-2345-GHJK",
        )
        ensure_customer.assert_called_once_with(
            self.assistant,
            "55555555-5555-5555-5555-555555555555",
            "v" * 64,
        )
        self.assertEqual(result["customer_id"], "44444444-4444-4444-4444-444444444444")
        self.assertEqual(
            rpc.call_args.args[1]["p_code_hash"],
            hashlib.sha256(b"BCDF2345GHJK").hexdigest(),
        )

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_wrong_code_response_is_mapped_to_unauthorized(self, ensure_customer, rpc):
        rpc.return_value = {"success": False}
        with self.assertRaises(HTTPException) as context:
            service.verify_recovery_challenge(
                self.assistant,
                "55555555-5555-5555-5555-555555555555",
                "v" * 64,
                "33333333-3333-3333-3333-333333333333",
                "BCDF2345GHJK",
            )
        self.assertEqual(context.exception.status_code, 401)

    def test_invalid_code_shape_is_rejected_before_rpc(self):
        with self.assertRaises(HTTPException) as context:
            service.verify_recovery_challenge(
                self.assistant,
                "55555555-5555-5555-5555-555555555555",
                "v" * 64,
                "33333333-3333-3333-3333-333333333333",
                "1234",
            )
        self.assertEqual(context.exception.status_code, 422)

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_rpc_verification_failures_are_generic(self, ensure_customer, rpc):
        rpc.side_effect = RuntimeError("Recovery verification failed")
        with self.assertRaises(HTTPException) as context:
            service.verify_recovery_challenge(
                self.assistant,
                "55555555-5555-5555-5555-555555555555",
                "v" * 64,
                "33333333-3333-3333-3333-333333333333",
                "BCDF2345GHJK",
            )
        self.assertEqual(context.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
