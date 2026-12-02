"""Offline tests for ORIA WhatsApp per-business connection onboarding."""
from __future__ import annotations

import os
import sys
import unittest
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

if "app.core.supabase" not in sys.modules:
    core_module = sys.modules.get("app.core")
    if core_module is None:
        core_module = types.ModuleType("app.core")
        core_module.__path__ = [str(BACKEND / "app" / "core")]
        sys.modules["app.core"] = core_module
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules["app.core.supabase"] = supabase_module

from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.services import oria_whatsapp_connection_service as connections


class WhatsAppConnectionServiceTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.original_supabase = connections.supabase
        os.environ["ORIA_WHATSAPP_META_APP_ID"] = "123456789"
        os.environ["ORIA_WHATSAPP_META_CONFIG_ID"] = "987654321"
        os.environ["ORIA_WHATSAPP_APP_SECRET"] = "test-app-secret"
        os.environ["ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN"] = "test-webhook-token"
        os.environ["ORIA_WHATSAPP_SESSION_SECRET"] = "test-session-secret"
        os.environ["ORIA_WHATSAPP_GRAPH_API_VERSION"] = "v27.0"
        os.environ["ORIA_WHATSAPP_TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        connections.supabase = self.original_supabase

    def test_signup_config_exposes_only_public_meta_configuration(self):
        result = connections.public_signup_config()
        self.assertTrue(result["ready"])
        self.assertEqual(result["app_id"], "123456789")
        self.assertEqual(result["config_id"], "987654321")
        self.assertNotIn("app_secret", result)
        self.assertNotIn("access_token", result)

    def test_token_encryption_round_trip(self):
        encrypted = connections._encrypt_token("business-access-token")
        self.assertNotEqual(encrypted, "business-access-token")
        self.assertEqual(connections._decrypt_token(encrypted), "business-access-token")

    def test_missing_encryption_key_fails_closed(self):
        os.environ.pop("ORIA_WHATSAPP_TOKEN_ENCRYPTION_KEY")
        with self.assertRaises(connections.WhatsAppConnectionError):
            connections._encrypt_token("secret")

    def test_invalid_meta_ids_are_rejected(self):
        with self.assertRaises(HTTPException):
            connections._validate_id("bad-id", "phone")


    def test_token_expiry_is_detected_and_unparseable_values_fail_closed(self):
        self.assertTrue(connections._is_token_expired({
            "token_expires_at": "2000-01-01T00:00:00+00:00"
        }))
        self.assertFalse(connections._is_token_expired({
            "token_expires_at": "2999-01-01T00:00:00+00:00"
        }))
        self.assertTrue(connections._is_token_expired({
            "token_expires_at": "not-a-date"
        }))

    @patch("app.services.oria_whatsapp_connection_service._deactivate_expired_connection")
    @patch("app.services.oria_whatsapp_connection_service._decrypt_token")
    def test_expired_phone_connection_is_not_used(self, decrypt, deactivate):
        expired = {
            "id": "expired-connection",
            "phone_number_id": "1234567891",
            "token_expires_at": "2000-01-01T00:00:00+00:00",
            "access_token_encrypted": "encrypted",
        }
        table = MagicMock()
        table.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(data=[expired])
        fake_db = MagicMock()
        fake_db.table.return_value = table
        connections.supabase = fake_db
        result = connections.get_connection_for_phone("1234567891")
        self.assertIsNone(result)
        deactivate.assert_called_once_with(expired)
        decrypt.assert_not_called()


    @patch("app.services.oria_whatsapp_connection_service._check_owner_resources")
    @patch("app.services.oria_whatsapp_connection_service.get_owner_connection", return_value=None)
    @patch("app.services.oria_whatsapp_connection_service._meta_request")
    def test_signup_rejects_phone_not_owned_by_selected_messaging_account(
        self, meta_request, get_current, check_owner
    ):
        meta_request.side_effect = [
            {"access_token": "customer-token"},
            {"success": True},
            {"data": [{"id": "9999999999", "display_phone_number": "+241 06000000"}]},
        ]
        check_owner.return_value = {"id": "12345678-1234-1234-1234-123456789012", "is_public": True}
        with self.assertRaises(HTTPException) as raised:
            connections.start_embedded_signup(
                owner_user_id="owner-uuid",
                business_id="business-uuid",
                assistant_id="12345678-1234-1234-1234-123456789012",
                code="short-lived-meta-code-value",
                phone_number_id="1234567891",
                messaging_account_id="1234567890",
                meta_business_id="1234567892",
                is_on_biz_app=False,
            )
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(meta_request.call_args.args[:2], ("GET", "1234567890/phone_numbers"))

    @patch("app.services.oria_whatsapp_connection_service._check_owner_resources")
    @patch("app.services.oria_whatsapp_connection_service.get_owner_connection", return_value=None)
    @patch("app.services.oria_whatsapp_connection_service._meta_request")
    def test_standard_signup_is_persisted_pending_customer_pin(
        self, meta_request, get_current, check_owner
    ):
        meta_request.side_effect = [
            {"access_token": "customer-business-token", "expires_in": 5184000},
            {"success": True},
            {"data": [{"id": "1234567891", "display_phone_number": "+241 06000000", "verified_name": "Entreprise Test"}]},
        ]
        saved_row = {
            "id": "connection-1",
            "owner_user_id": "owner-uuid",
            "business_id": "business-uuid",
            "assistant_id": "12345678-1234-1234-1234-123456789012",
            "messaging_account_id": "1234567890",
            "phone_number_id": "1234567891",
            "status": "pending_pin",
            "display_phone_number": "+241 06000000",
            "verified_name": "Entreprise Test",
            "is_on_biz_app": False,
        }
        fake_table = MagicMock()
        fake_table.insert.return_value.execute.return_value = SimpleNamespace(data=[saved_row])
        fake_db = MagicMock()
        fake_db.table.return_value = fake_table
        connections.supabase = fake_db
        check_owner.return_value = {"id": saved_row["assistant_id"], "is_public": True}
        result = connections.start_embedded_signup(
            owner_user_id="owner-uuid",
            business_id="business-uuid",
            assistant_id=saved_row["assistant_id"],
            code="short-lived-meta-code-value",
            phone_number_id="1234567891",
            messaging_account_id="1234567890",
            meta_business_id="1234567892",
            is_on_biz_app=False,
        )
        self.assertEqual(result["status"], "pending_pin")
        self.assertTrue(result["requires_pin"])
        self.assertFalse(result["connected"])
        self.assertEqual(result["display_phone_number"], "+241 06000000")
        self.assertEqual(meta_request.call_args_list[1].args[:2], ("POST", "1234567890/subscribed_apps"))
        persisted = fake_table.insert.call_args.args[0]
        self.assertNotEqual(persisted["access_token_encrypted"], "customer-business-token")

    @patch("app.services.oria_whatsapp_connection_service._check_owner_resources")
    @patch("app.services.oria_whatsapp_connection_service.get_owner_connection", return_value=None)
    @patch("app.services.oria_whatsapp_connection_service._meta_request")
    def test_whatsapp_business_app_coexistence_skips_phone_registration(
        self, meta_request, get_current, check_owner
    ):
        meta_request.side_effect = [
            {"access_token": "coexistence-token"},
            {"success": True},
            {"data": [{"id": "1234567891", "display_phone_number": "+241 06000000", "verified_name": "Entreprise Test"}]},
        ]
        saved_row = {
            "id": "connection-2",
            "owner_user_id": "owner-uuid",
            "business_id": "business-uuid",
            "assistant_id": "12345678-1234-1234-1234-123456789012",
            "messaging_account_id": "1234567890",
            "phone_number_id": "1234567891",
            "status": "connected",
            "display_phone_number": "+241 06000000",
            "verified_name": "Entreprise Test",
            "is_on_biz_app": True,
            "connected_at": "2026-12-02T00:00:00+00:00",
        }
        fake_table = MagicMock()
        fake_table.insert.return_value.execute.return_value = SimpleNamespace(data=[saved_row])
        fake_db = MagicMock()
        fake_db.table.return_value = fake_table
        connections.supabase = fake_db
        check_owner.return_value = {"id": saved_row["assistant_id"], "is_public": True}
        result = connections.start_embedded_signup(
            owner_user_id="owner-uuid",
            business_id="business-uuid",
            assistant_id=saved_row["assistant_id"],
            code="short-lived-meta-code-value",
            phone_number_id="1234567891",
            messaging_account_id="1234567890",
            meta_business_id="1234567892",
            is_on_biz_app=True,
        )
        self.assertTrue(result["connected"])
        self.assertFalse(result["requires_pin"])
        self.assertEqual(meta_request.call_count, 3)
        self.assertFalse(any("register" in str(call.args) for call in meta_request.call_args_list))

    @patch("app.services.oria_whatsapp_connection_service.get_owner_connection")
    @patch("app.services.oria_whatsapp_connection_service._meta_request")
    def test_phone_registration_uses_encrypted_token_and_saves_connected_state(
        self, meta_request, get_current
    ):
        encrypted = connections._encrypt_token("customer-token")
        row = {
            "id": "connection-3",
            "owner_user_id": "owner-uuid",
            "business_id": "business-uuid",
            "phone_number_id": "1234567891",
            "access_token_encrypted": encrypted,
            "status": "pending_pin",
        }
        get_current.return_value = row
        updated_row = {**row, "status": "connected", "connected_at": "2026-12-02T00:00:00+00:00"}
        fake_table = MagicMock()
        fake_table.update.return_value.eq.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[updated_row])
        fake_db = MagicMock()
        fake_db.table.return_value = fake_table
        connections.supabase = fake_db
        result = connections.complete_phone_registration(
            owner_user_id="owner-uuid", business_id="business-uuid", pin="123456"
        )
        self.assertTrue(result["connected"])
        self.assertEqual(meta_request.call_args.args[:2], ("POST", "1234567891/register"))
        self.assertEqual(meta_request.call_args.kwargs["token"], "customer-token")
        self.assertEqual(meta_request.call_args.kwargs["payload"]["pin"], "123456")


if __name__ == "__main__":
    unittest.main()
