"""Offline tests for the Commerce projection of existing Assistant requests."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.oria_commerce_service import CommerceError, OriaCommerceService


USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
ASSISTANT_ID = "33333333-3333-4333-8333-333333333333"
REQUEST_ID = "22222222-2222-4222-8222-222222222222"


class FakeRpc:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.rpc_calls.append((self.name, self.params))
        result = self.client.rpc_response
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(data=result)


class FakeTableQuery:
    def __init__(self, client, table):
        self.client = client
        self.table = table
        self.fields = None
        self.request_ids = []

    def select(self, fields):
        self.fields = fields
        return self

    def in_(self, field, values):
        assert field == "request_id"
        self.request_ids = list(values)
        return self

    def execute(self):
        self.client.table_calls.append((self.table, self.fields, self.request_ids))
        if self.client.table_error:
            raise self.client.table_error
        return SimpleNamespace(data=self.client.email_rows)


class FakeSupabase:
    def __init__(self):
        self.rpc_response = []
        self.rpc_calls = []
        self.table_calls = []
        self.email_rows = []
        self.table_error = None

    def rpc(self, name, params):
        return FakeRpc(self, name, params)

    def table(self, name):
        return FakeTableQuery(self, name)


class AssistantInboxServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeSupabase()
        self.service = OriaCommerceService(self.client)

    def test_search_filters_and_existing_email_state_are_projected_without_duplicate_request(self):
        self.client.rpc_response = [{
            "id": REQUEST_ID,
            "assistant_id": ASSISTANT_ID,
            "customer_name": "Awa",
            "commerce_customer_id": "55555555-5555-4555-8555-555555555555",
        }]
        self.client.email_rows = [{
            "request_id": REQUEST_ID,
            "status": "sent",
            "attempt_count": 1,
            "sent_at": "2026-12-03T10:00:00Z",
            "last_error": None,
        }]

        rows = self.service.list_assistant_requests(
            USER_ID, BUSINESS_ID,
            status="pending",
            limit=25,
            offset=50,
            search="Awa",
            assistant_id=ASSISTANT_ID,
        )

        name, params = self.client.rpc_calls[0]
        self.assertEqual(name, "oria_commerce_assistant_requests_list_v1")
        self.assertEqual(params["p_search"], "Awa")
        self.assertEqual(params["p_assistant_id"], ASSISTANT_ID)
        self.assertEqual(params["p_offset"], 50)
        self.assertEqual(rows[0]["id"], REQUEST_ID)
        self.assertEqual(rows[0]["email_delivery"]["status"], "sent")
        self.assertEqual(self.client.table_calls[0][0], "oria_assistant_email_outbox")
        self.assertEqual(self.client.table_calls[0][2], [REQUEST_ID])

    def test_email_queue_failure_does_not_hide_existing_request(self):
        self.client.rpc_response = [{"id": REQUEST_ID}]
        self.client.table_error = RuntimeError("email queue unavailable")

        rows = self.service.list_assistant_requests(USER_ID, BUSINESS_ID)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], REQUEST_ID)
        self.assertIsNone(rows[0]["email_delivery"])

    def test_search_length_is_validated_before_rpc(self):
        with self.assertRaises(CommerceError) as error:
            self.service.list_assistant_requests(USER_ID, BUSINESS_ID, search="x" * 121)

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.client.rpc_calls, [])

    def test_assistant_filter_uuid_is_validated_before_rpc(self):
        with self.assertRaises(CommerceError) as error:
            self.service.list_assistant_requests(USER_ID, BUSINESS_ID, assistant_id="not-a-uuid")

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.client.rpc_calls, [])


if __name__ == "__main__":
    unittest.main()
