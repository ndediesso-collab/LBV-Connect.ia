"""Offline regression tests for manually validated Assistant PDF delivery."""
from __future__ import annotations

import hashlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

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

from app.services.oria_commerce_assistant_documents_service import (  # noqa: E402
    AssistantDocumentError,
    BUCKET,
    MAX_PDF_BYTES,
    OriaCommerceAssistantDocumentsService,
)


USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
REQUEST_ID = "22222222-2222-4222-8222-222222222222"
ASSISTANT_ID = "33333333-3333-4333-8333-333333333333"
CONVERSATION_ID = "44444444-4444-4444-8444-444444444444"
PDF = b"%PDF-1.7\n% ORIA test file\n"


class FakeRpc:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.rpc_calls.append((self.name, self.params))
        result = self.client.responses.get(self.name, {})
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(data=result)


class FakeDbError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class FakeBucket:
    def __init__(self, storage):
        self.storage = storage

    def upload(self, path, data, file_options=None):
        self.storage.uploads.append((path, data, file_options))

    def remove(self, paths):
        self.storage.removals.append(list(paths))

    def download(self, path):
        self.storage.downloads.append(path)
        return self.storage.download_data


class FakeStorage:
    def __init__(self):
        self.uploads = []
        self.removals = []
        self.downloads = []
        self.download_data = PDF

    def from_(self, bucket_name):
        assert bucket_name == BUCKET
        return FakeBucket(self)


class FakeSupabase:
    def __init__(self):
        self.rpc_calls = []
        self.responses = {}
        self.storage = FakeStorage()

    def rpc(self, name, params):
        return FakeRpc(self, name, params)


class AssistantDocumentServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeSupabase()
        self.service = OriaCommerceAssistantDocumentsService(self.client)

    def test_validation_uses_verified_commerce_scope(self):
        self.client.responses["oria_commerce_assistant_request_validate_v1"] = {
            "request_id": REQUEST_ID,
            "business_id": BUSINESS_ID,
            "merchant_validated_at": "2026-12-03T00:00:00Z",
        }

        result = self.service.validate_request(USER_ID, BUSINESS_ID, REQUEST_ID)

        name, params = self.client.rpc_calls[0]
        self.assertEqual(name, "oria_commerce_assistant_request_validate_v1")
        self.assertEqual(params, {
            "p_user_id": USER_ID,
            "p_business_id": BUSINESS_ID,
            "p_request_id": REQUEST_ID,
        })
        self.assertEqual(result["request_id"], REQUEST_ID)

    def test_pdf_is_uploaded_to_private_bucket_then_published_by_rpc(self):
        self.client.responses["oria_commerce_assistant_document_publish_v1"] = {
            "id": str(uuid4()),
            "request_id": REQUEST_ID,
            "file_name": "ticket.pdf",
        }

        result = self.service.publish_pdf(
            USER_ID, BUSINESS_ID, REQUEST_ID,
            document_type="ticket",
            title="Ticket événement",
            file_name="../../Ticket evenement.pdf",
            pdf_bytes=PDF,
        )

        self.assertEqual(result["request_id"], REQUEST_ID)
        self.assertEqual(len(self.client.storage.uploads), 1)
        path, data, options = self.client.storage.uploads[0]
        self.assertTrue(path.startswith(f"{BUSINESS_ID}/{REQUEST_ID}/"))
        self.assertTrue(path.endswith(".pdf"))
        self.assertEqual(data, PDF)
        self.assertEqual(options["content-type"], "application/pdf")
        self.assertEqual(options["upsert"], "false")
        rpc_name, rpc_params = self.client.rpc_calls[0]
        self.assertEqual(rpc_name, "oria_commerce_assistant_document_publish_v1")
        self.assertEqual(rpc_params["p_storage_path"], path)
        self.assertEqual(rpc_params["p_file_name"], "Ticket_evenement.pdf")
        self.assertEqual(self.client.storage.removals, [])

    def test_non_pdf_and_oversized_files_are_rejected_before_upload(self):
        with self.assertRaises(AssistantDocumentError) as invalid:
            self.service.publish_pdf(
                USER_ID, BUSINESS_ID, REQUEST_ID,
                document_type="ticket", title="Ticket", file_name="ticket.pdf",
                pdf_bytes=b"not a PDF",
            )
        self.assertEqual(invalid.exception.status_code, 422)

        with self.assertRaises(AssistantDocumentError) as too_large:
            self.service.publish_pdf(
                USER_ID, BUSINESS_ID, REQUEST_ID,
                document_type="ticket", title="Ticket", file_name="ticket.pdf",
                pdf_bytes=b"%PDF-" + (b"x" * MAX_PDF_BYTES),
            )
        self.assertEqual(too_large.exception.status_code, 413)
        self.assertEqual(self.client.storage.uploads, [])

    def test_failed_database_publish_removes_uploaded_private_file(self):
        self.client.responses["oria_commerce_assistant_document_publish_v1"] = FakeDbError("55000")

        with self.assertRaises(AssistantDocumentError) as error:
            self.service.publish_pdf(
                USER_ID, BUSINESS_ID, REQUEST_ID,
                document_type="receipt", title="Reçu", file_name="recu.pdf",
                pdf_bytes=PDF,
            )

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(len(self.client.storage.uploads), 1)
        uploaded_path = self.client.storage.uploads[0][0]
        self.assertEqual(self.client.storage.removals, [[uploaded_path]])

    def test_public_pdf_requires_same_visitor_secret_hash_and_conversation(self):
        document_id = str(uuid4())
        self.client.responses["oria_commerce_assistant_document_public_get_v1"] = {
            "id": document_id,
            "storage_path": f"{BUSINESS_ID}/{REQUEST_ID}/{document_id}.pdf",
            "file_name": "ticket.pdf",
        }
        token = "visitor-secret-that-is-long-enough-for-test"

        payload, file_name = self.service.get_public_pdf(
            ASSISTANT_ID, CONVERSATION_ID, document_id, token,
        )

        name, params = self.client.rpc_calls[0]
        self.assertEqual(name, "oria_commerce_assistant_document_public_get_v1")
        self.assertEqual(params["p_visitor_token_sha256"], hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(params["p_conversation_id"], CONVERSATION_ID)
        self.assertEqual(payload, PDF)
        self.assertEqual(file_name, "ticket.pdf")
        self.assertEqual(len(self.client.storage.downloads), 1)

    def test_short_visitor_token_is_rejected_before_database_lookup(self):
        with self.assertRaises(AssistantDocumentError) as error:
            self.service.get_public_pdf(ASSISTANT_ID, CONVERSATION_ID, str(uuid4()), "short")
        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(self.client.rpc_calls, [])


if __name__ == "__main__":
    unittest.main()
