"""HTTP-level tests for ORIA Commerce C2 authentication and route contracts."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Import the route module without initializing a real Supabase client or
# requiring production environment variables in the test runner.
if "app.core.supabase" not in sys.modules:
    core_module = sys.modules.get("app.core")
    if core_module is None:
        core_module = types.ModuleType("app.core")
        core_module.__path__ = [str(BACKEND / "app" / "core")]
        sys.modules["app.core"] = core_module
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules["app.core.supabase"] = supabase_module

from app.route import oria_commerce_customers as routes  # noqa: E402


USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
CUSTOMER_ID = "22222222-2222-4222-8222-222222222222"


class FakeAuth:
    def get_user(self, token: str):
        if token != "valid-access-token":
            raise RuntimeError("invalid token")
        return SimpleNamespace(user=SimpleNamespace(id=USER_ID))


class FakeSupabase:
    auth = FakeAuth()


class FakeCustomerService:
    def __init__(self):
        self.calls = []

    def create_customer(self, user_id, business_id, fields):
        self.calls.append(("create_customer", user_id, business_id, fields))
        return {"id": CUSTOMER_ID, "business_id": business_id, "display_name": fields["display_name"]}

    def list_customers(self, user_id, business_id, *, search, status, limit, offset):
        self.calls.append(("list_customers", user_id, business_id, search, status, limit, offset))
        return [{"id": CUSTOMER_ID, "business_id": business_id, "display_name": "Client HTTP", "status": "lead"}]

    def get_customer(self, user_id, business_id, customer_id):
        self.calls.append(("get_customer", user_id, business_id, customer_id))
        return {"customer": {"id": customer_id}, "identities": []}

    def update_customer(self, user_id, business_id, customer_id, fields):
        self.calls.append(("update_customer", user_id, business_id, customer_id, fields))
        return {"id": customer_id, **fields}

    def add_identity(self, user_id, business_id, customer_id, **fields):
        self.calls.append(("add_identity", user_id, business_id, customer_id, fields))
        return {"id": str(uuid4()), **fields}

    def list_activities(self, user_id, business_id, customer_id, *, limit, offset):
        self.calls.append(("list_activities", user_id, business_id, customer_id, limit, offset))
        return []

    def create_activity(self, user_id, business_id, customer_id, fields):
        self.calls.append(("create_activity", user_id, business_id, customer_id, fields))
        return {"id": str(uuid4()), **fields}


class OriaCommerceC2RouteTests(unittest.TestCase):
    def setUp(self):
        self.fake_service = FakeCustomerService()
        routes.supabase = FakeSupabase()
        routes.customer_service = self.fake_service
        app = FastAPI()
        app.include_router(routes.router)
        self.http = TestClient(app)
        self.base = f"/commerce/businesses/{BUSINESS_ID}/customers"
        self.auth = {"Authorization": "Bearer valid-access-token"}

    def tearDown(self):
        self.http.close()

    def test_missing_or_invalid_bearer_token_is_rejected(self):
        response = self.http.get(self.base)
        self.assertEqual(response.status_code, 401)
        invalid = self.http.get(self.base, headers={"Authorization": "Bearer not-valid"})
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(self.fake_service.calls, [])

    def test_customer_create_uses_verified_token_identity_not_user_id_header(self):
        response = self.http.post(
            self.base,
            headers={**self.auth, "user-id": "99999999-9999-4999-8999-999999999999"},
            json={"display_name": "  Client HTTP  ", "source_channel": "web"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["customer"]["id"], CUSTOMER_ID)
        call = self.fake_service.calls[0]
        self.assertEqual(call[0], "create_customer")
        self.assertEqual(call[1], USER_ID)
        self.assertEqual(call[2], BUSINESS_ID)
        self.assertEqual(call[3]["display_name"], "  Client HTTP  ")

    def test_list_filters_and_pagination_are_forwarded(self):
        response = self.http.get(
            self.base,
            headers=self.auth,
            params={"search": "Awa", "status": "lead", "limit": 10, "offset": 20},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["customers"][0]["id"], CUSTOMER_ID)
        self.assertEqual(
            self.fake_service.calls[0],
            ("list_customers", USER_ID, BUSINESS_ID, "Awa", "lead", 10, 20),
        )

    def test_extra_create_fields_are_rejected(self):
        response = self.http.post(
            self.base,
            headers=self.auth,
            json={"display_name": "Client HTTP", "owner_user_id": USER_ID},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.fake_service.calls, [])

    def test_activity_timestamp_must_include_explicit_timezone(self):
        response = self.http.post(
            f"{self.base}/{CUSTOMER_ID}/activities",
            headers=self.auth,
            json={
                "activity_type": "meeting",
                "subject": "Rendez-vous",
                "content": "Confirmer la commande",
                "occurred_at": "2026-12-02T10:30:00",
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.fake_service.calls, [])

    def test_activity_timestamp_with_timezone_is_accepted(self):
        response = self.http.post(
            f"{self.base}/{CUSTOMER_ID}/activities",
            headers=self.auth,
            json={
                "activity_type": "meeting",
                "channel": "whatsapp",
                "direction": "inbound",
                "subject": "Rendez-vous",
                "content": "Confirmer la commande",
                "occurred_at": "2026-12-02T10:30:00+01:00",
            },
        )
        self.assertEqual(response.status_code, 201)
        call = self.fake_service.calls[0]
        self.assertEqual(call[1], USER_ID)
        self.assertEqual(call[2], BUSINESS_ID)
        self.assertEqual(call[3], CUSTOMER_ID)
        self.assertEqual(call[4]["occurred_at"].utcoffset().total_seconds(), 3600)


if __name__ == "__main__":
    unittest.main()
