"""Offline tests for the ORIA WhatsApp Cloud API adapter and webhook."""
from __future__ import annotations

import hashlib
import hmac
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Isolate the transport tests from Supabase and the paid assistant provider.
if "app.core.supabase" not in sys.modules:
    core_module = sys.modules.get("app.core")
    if core_module is None:
        core_module = types.ModuleType("app.core")
        core_module.__path__ = [str(BACKEND / "app" / "core")]
        sys.modules["app.core"] = core_module
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules["app.core.supabase"] = supabase_module

assistant_module = types.ModuleType("app.services.oria_assistant_service")
assistant_module.get_public_assistant_for_generation = lambda slug: {}
assistant_module.send_visitor_message = lambda **kwargs: {}
assistant_module.start_visitor_conversation = lambda *args, **kwargs: {}
sys.modules["app.services.oria_assistant_service"] = assistant_module

requests_module = types.ModuleType("app.services.oria_assistant_requests_service")
requests_module.cancel_visitor_request_draft = lambda **kwargs: {}
requests_module.confirm_visitor_request = lambda **kwargs: {}
requests_module.visitor_pending_request = lambda *args, **kwargs: None
sys.modules["app.services.oria_assistant_requests_service"] = requests_module

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import oria_whatsapp_cloud_service as cloud
from app.route.oria_whatsapp import router


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class WhatsAppCloudServiceTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        os.environ["ORIA_WHATSAPP_ACCESS_TOKEN"] = "test-access-token"
        os.environ["ORIA_WHATSAPP_PHONE_NUMBER_ID"] = "123456789"
        os.environ["ORIA_WHATSAPP_GRAPH_API_VERSION"] = "v27.0"
        os.environ.pop("ORIA_WHATSAPP_TICKET_TEMPLATE_NAME", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)

    def test_webhook_signature_uses_hmac_sha256(self):
        body = b'{"object":"whatsapp_business_account"}'
        secret = "app-secret"
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(cloud.verify_webhook_signature(body, signature, secret))
        self.assertFalse(cloud.verify_webhook_signature(body, "sha256=wrong", secret))
        self.assertFalse(cloud.verify_webhook_signature(body, None, secret))

    def test_recipient_is_normalized_and_invalid_number_rejected(self):
        self.assertEqual(cloud.normalize_whatsapp_recipient("+241 06 00 00 00"), "24106000000")
        self.assertEqual(cloud.normalize_whatsapp_recipient("077379848"), "241077379848")
        with self.assertRaises(cloud.WhatsAppCloudError):
            cloud.normalize_whatsapp_recipient("bad-number")

    @patch("app.services.oria_whatsapp_cloud_service.httpx.post")
    def test_send_text_uses_phone_number_id_and_bearer_token(self, mocked_post):
        mocked_post.return_value = FakeResponse(payload={"messages": [{"id": "wamid.test"}]})
        message_id = cloud.send_whatsapp_text("+24106000000", "Bonjour")
        self.assertEqual(message_id, "wamid.test")
        args, kwargs = mocked_post.call_args
        self.assertEqual(args[0], "https://graph.facebook.com/v27.0/123456789/messages")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-access-token")
        self.assertEqual(kwargs["json"]["to"], "24106000000")

    @patch("app.services.oria_whatsapp_cloud_service.httpx.post")
    def test_pdf_delivery_uploads_then_sends_document(self, mocked_post):
        mocked_post.side_effect = [
            FakeResponse(payload={"id": "media-1"}),
            FakeResponse(payload={"messages": [{"id": "wamid.document"}]}),
        ]
        result = cloud.send_whatsapp_pdf(
            "+24106000000", b"%PDF-test", "06000000_JEA.pdf", "Jean|After School Party|EVT-123"
        )
        self.assertEqual(result["message_id"], "wamid.document")
        self.assertEqual(result["mode"], "customer_service_window")
        self.assertEqual(mocked_post.call_count, 2)
        self.assertEqual(mocked_post.call_args.kwargs["json"]["type"], "document")

    def test_webhook_get_returns_challenge_only_for_matching_token(self):
        os.environ["ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN"] = "verify-secret"
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            accepted = client.get(
                "/webhooks/whatsapp",
                params={"hub.mode": "subscribe", "hub.verify_token": "verify-secret", "hub.challenge": "12345"},
            )
            rejected = client.get(
                "/webhooks/whatsapp",
                params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
            )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.text, "12345")
        self.assertEqual(rejected.status_code, 403)

    def test_webhook_rejects_invalid_post_signature(self):
        os.environ["ORIA_WHATSAPP_APP_SECRET"] = "app-secret"
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            response = client.post(
                "/webhooks/whatsapp",
                content=b'{"object":"whatsapp_business_account","entry":[]}',
                headers={"X-Hub-Signature-256": "sha256=invalid"},
            )
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
