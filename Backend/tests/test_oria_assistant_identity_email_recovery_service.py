from __future__ import annotations

import hashlib
import hmac
import os
import unittest
from unittest.mock import patch, Mock

from fastapi import HTTPException

from app.services import oria_assistant_identity_service as service


class TestOriaAssistantEmailIdentityRecovery(unittest.TestCase):
    def setUp(self):
        self.assistant = {
            "id": "11111111-1111-1111-1111-111111111111",
            "owner_user_id": "99999999-9999-4999-8999-999999999999",
            "commerce_business_id": "22222222-2222-2222-2222-222222222222",
        }
        self.conversation_id = "55555555-5555-4555-8555-555555555555"
        self.visitor_token = "v" * 64
        self.challenge_id = "33333333-3333-4333-8333-333333333333"

    def tearDown(self):
        os.environ.pop("ORIA_ASSISTANT_RECOVERY_HMAC_KEY", None)
        os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)

    def test_email_otp_hmac_reuses_supabase_secret_and_supports_dedicated_override(self):
        os.environ.pop("ORIA_ASSISTANT_RECOVERY_HMAC_KEY", None)
        os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)
        with self.assertRaises(HTTPException) as context:
            service._email_recovery_code_hash("12345678")
        self.assertEqual(context.exception.status_code, 503)

        service_key = "s" * 48
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = service_key
        derived_pepper = hmac.new(
            service_key.encode("utf-8"),
            b"oria-assistant-email-recovery:pepper:v1",
            hashlib.sha256,
        ).digest()
        derived_digest = service._email_recovery_code_hash("12345678")
        expected_derived = hmac.new(
            derived_pepper,
            b"oria-assistant-email-recovery:v1:12345678",
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(derived_digest, expected_derived)

        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "k" * 48
        digest = service._email_recovery_code_hash("12345678")
        expected = hmac.new(
            b"k" * 48,
            b"oria-assistant-email-recovery:v1:12345678",
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(digest, expected)
        self.assertEqual(len(digest), 64)

        with self.assertRaises(HTTPException) as context:
            service._email_recovery_code_hash("1234")
        self.assertEqual(context.exception.status_code, 422)

    @patch.object(service, "ensure_visitor_customer")
    @patch.object(service, "_run_rpc")
    @patch("app.services.oria_assistant_email_worker.worker_ready", return_value=True)
    @patch("app.services.oria_assistant_email_worker.send_transactional_email")
    def test_start_sends_otp_to_matching_candidate_and_persists_only_hmac(
        self, send_email, worker_ready, rpc, ensure_customer
    ):
        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "p" * 48
        rpc.return_value = {
            "success": True,
            "challenge_id": self.challenge_id,
            "target_email": "client@example.test",
            "expires_at": "2026-12-03T12:10:00+01:00",
        }

        result = service.start_email_recovery(
            self.assistant,
            self.conversation_id,
            self.visitor_token,
            "CLIENT@example.test",
        )

        self.assertEqual(result["challenge_id"], self.challenge_id)
        self.assertIn("Si cette adresse correspond", result["message"])
        ensure_customer.assert_called_once()
        args = rpc.call_args.args[1]
        self.assertEqual(args["p_email"], "client@example.test")
        self.assertEqual(len(args["p_code_hmac_sha256"]), 64)
        body = send_email.call_args.args[0]
        self.assertEqual(body["to_email"], "client@example.test")
        self.assertEqual(body["subject"], "Votre code de récupération ORIA")
        text = body["text_content"]
        code = text.split("Votre code : ", 1)[1].split("\n", 1)[0]
        self.assertEqual(len(code), service.EMAIL_RECOVERY_CODE_LENGTH)
        self.assertTrue(code.isdigit())
        self.assertEqual(
            args["p_code_hmac_sha256"],
            hmac.new(
                b"p" * 48,
                f"oria-assistant-email-recovery:v1:{code}".encode("ascii"),
                hashlib.sha256,
            ).hexdigest(),
        )
        self.assertNotIn(code, str(args))

    @patch.object(service, "ensure_visitor_customer")
    @patch.object(service, "_run_rpc")
    @patch("app.services.oria_assistant_email_worker.worker_ready", return_value=True)
    @patch("app.services.oria_assistant_email_worker.send_transactional_email")
    def test_unmatched_email_gets_same_public_shape_without_sending(self, send_email, worker_ready, rpc, ensure_customer):
        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "p" * 48
        rpc.return_value = {"success": True, "challenge_id": None}
        result = service.start_email_recovery(
            self.assistant,
            self.conversation_id,
            self.visitor_token,
            "unknown@example.test",
        )
        self.assertTrue(result["success"])
        self.assertTrue(result["challenge_id"])
        self.assertIn("Si cette adresse correspond", result["message"])
        send_email.assert_not_called()

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_verify_uses_peppered_hmac(self, ensure_customer, rpc):
        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "p" * 48
        rpc.return_value = {
            "success": True,
            "customer_id": "44444444-4444-4444-8444-444444444444",
            "display_name": "Client Test",
            "identity_recovered_at": "2026-12-03T12:10:00+01:00",
            "conversation_count": 4,
        }
        result = service.verify_email_recovery(
            self.assistant,
            self.conversation_id,
            self.visitor_token,
            self.challenge_id,
            "12345678",
        )
        self.assertEqual(result["conversation_count"], 4)
        self.assertEqual(
            rpc.call_args.args[1]["p_code_hmac_sha256"],
            hmac.new(
                b"p" * 48,
                b"oria-assistant-email-recovery:v1:12345678",
                hashlib.sha256,
            ).hexdigest(),
        )

    @patch.object(service, "_run_rpc")
    @patch.object(service, "ensure_visitor_customer")
    def test_invalid_otp_is_unauthorized(self, ensure_customer, rpc):
        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "p" * 48
        rpc.return_value = {"success": False}
        with self.assertRaises(HTTPException) as context:
            service.verify_email_recovery(
                self.assistant,
                self.conversation_id,
                self.visitor_token,
                self.challenge_id,
                "12345678",
            )
        self.assertEqual(context.exception.status_code, 401)

    @patch.object(service, "ensure_visitor_customer")
    @patch.object(service, "_run_rpc")
    @patch("app.services.oria_assistant_email_worker.worker_ready", return_value=True)
    @patch("app.services.oria_assistant_email_worker.send_transactional_email", side_effect=RuntimeError("delivery failed"))
    def test_failed_brevo_delivery_cancels_the_challenge(
        self, send_email, worker_ready, rpc, ensure_customer
    ):
        os.environ["ORIA_ASSISTANT_RECOVERY_HMAC_KEY"] = "p" * 48
        rpc.side_effect = [
            {
                "success": True,
                "challenge_id": self.challenge_id,
                "target_email": "client@example.test",
                "expires_at": "2026-12-03T12:10:00+01:00",
            },
            {"success": True},
        ]
        with self.assertRaises(HTTPException) as context:
            service.start_email_recovery(
                self.assistant,
                self.conversation_id,
                self.visitor_token,
                "client@example.test",
            )
        self.assertEqual(context.exception.status_code, 503)
        self.assertEqual(rpc.call_count, 2)
        self.assertEqual(
            rpc.call_args_list[1].args[0],
            "oria_commerce_assistant_identity_email_recovery_cancel_v1",
        )


if __name__ == "__main__":
    unittest.main()
