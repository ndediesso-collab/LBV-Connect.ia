"""Offline service and SQL contract tests for ORIA Activity foundation and CRM C13."""
from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module

commerce = load_module("oria_commerce_c13_commerce_service", BACKEND / "app/services/oria_commerce_service.py")
crm = load_module("oria_commerce_c13_customer_service", BACKEND / "app/services/oria_commerce_customers_service.py")
from app.services.oria_commerce_service import CommerceError  # noqa: E402

USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
CUSTOMER_ID = "22222222-2222-4222-8222-222222222222"
IDENTITY_ID = "33333333-3333-4333-8333-333333333333"


class FakeRpc:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        response = self.client.responses.get(self.name, {})
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(data=response)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.responses = {}

    def rpc(self, name, params):
        return FakeRpc(self, name, params)


class ActivityProfileTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.service = commerce.OriaCommerceService(self.client)

    def test_update_activity_uses_compatibility_business_id_and_profile_rpc(self):
        self.client.responses["oria_commerce_get_context_v1"] = {
            "id": BUSINESS_ID, "name": "Location Auto", "description": "Ancienne description",
            "business_type": "services", "country_code": "GA", "currency": "XAF",
            "timezone": "Africa/Libreville", "member": {"role": "owner"},
        }
        self.client.responses["oria_commerce_activity_update_v1"] = {
            "id": BUSINESS_ID, "name": "Location Auto Libreville", "business_type": "car_rental",
        }
        result = self.service.update_business(USER_ID, BUSINESS_ID, {
            "name": "Location Auto Libreville", "business_type": "car_rental",
        })
        self.assertEqual(result["id"], BUSINESS_ID)
        self.assertEqual(self.client.calls[0][0], "oria_commerce_get_context_v1")
        name, params = self.client.calls[1]
        self.assertEqual(name, "oria_commerce_activity_update_v1")
        self.assertEqual(params["p_business_id"], BUSINESS_ID)
        self.assertEqual(params["p_name"], "Location Auto Libreville")
        self.assertEqual(params["p_business_type"], "car_rental")
        self.assertEqual(params["p_description"], "Ancienne description")

    def test_update_activity_rejects_empty_or_unknown_fields(self):
        for fields in ({}, {"owner_user_id": USER_ID}):
            with self.subTest(fields=fields):
                with self.assertRaises(commerce.CommerceError):
                    self.service.update_business(USER_ID, BUSINESS_ID, fields)
        self.assertEqual(self.client.calls, [])


class CustomerIdentityMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.service = crm.OriaCommerceCustomerService(self.client)

    def test_identity_update_normalizes_and_uses_tenant_scoped_rpc(self):
        self.client.responses["oria_commerce_customer_identity_update_v1"] = {
            "id": IDENTITY_ID, "value_display": "Contact@Example.com",
        }
        result = self.service.update_identity(
            USER_ID, BUSINESS_ID, CUSTOMER_ID, IDENTITY_ID,
            channel="email", identity_type="email",
            value="Contact@Example.com", is_primary=True,
        )
        self.assertEqual(result["id"], IDENTITY_ID)
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_customer_identity_update_v1")
        self.assertEqual(params["p_business_id"], BUSINESS_ID)
        self.assertEqual(params["p_customer_id"], CUSTOMER_ID)
        self.assertEqual(params["p_identity_id"], IDENTITY_ID)
        self.assertEqual(params["p_value"], "Contact@Example.com")
        self.assertTrue(params["p_is_primary"])

    def test_identity_delete_uses_tenant_scoped_rpc(self):
        self.client.responses["oria_commerce_customer_identity_delete_v1"] = {
            "id": IDENTITY_ID, "deleted": True,
        }
        result = self.service.delete_identity(USER_ID, BUSINESS_ID, CUSTOMER_ID, IDENTITY_ID)
        self.assertTrue(result["deleted"])
        self.assertEqual(self.client.calls[0][0], "oria_commerce_customer_identity_delete_v1")
        self.assertEqual(self.client.calls[0][1]["p_customer_id"], CUSTOMER_ID)

    def test_identity_maintenance_rejects_invalid_input_before_rpc(self):
        with self.assertRaises(CommerceError):
            self.service.update_identity(
                USER_ID, BUSINESS_ID, CUSTOMER_ID, IDENTITY_ID,
                channel="email", identity_type="email", value="bad-email", is_primary=False,
            )
        with self.assertRaises(CommerceError):
            self.service.delete_identity(USER_ID, BUSINESS_ID, CUSTOMER_ID, "not-a-uuid")
        self.assertEqual(self.client.calls, [])


class C13SqlContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = (BACKEND / "oria_commerce_c13_activity_crm.sql").read_text(encoding="utf-8")

    def function(self, name: str) -> str:
        match = re.search(
            rf"create or replace function public\.{re.escape(name)}\s*\((.*?)\)\s*returns .*?\$function\$(.*?)\$function\$;",
            self.sql, re.I | re.S,
        )
        self.assertIsNotNone(match, f"Missing SQL function {name}")
        return match.group(0)

    def test_activity_update_requires_admin_or_owner_and_is_tenant_scoped(self):
        fn = self.function("oria_commerce_activity_update_v1")
        self.assertIn("security definer", fn.lower())
        self.assertIn("set search_path = pg_catalog, public", fn.lower())
        self.assertIn("v_role not in ('owner', 'admin')", fn)
        self.assertIn("v_business.archived_at is not null", fn)

    def test_crm_grid_returns_primary_contact_hints_and_notes(self):
        fn = self.function("oria_commerce_customer_list_v1")
        for field in ("c.notes", "as primary_phone", "as primary_email"):
            self.assertIn(field, fn)

    def test_identity_write_functions_are_role_gated_and_private(self):
        update = self.function("oria_commerce_customer_identity_update_v1")
        delete = self.function("oria_commerce_customer_identity_delete_v1")
        for fn in (update, delete):
            self.assertIn("security definer", fn.lower())
            self.assertIn("v_role not in ('owner', 'admin', 'operator')", fn)
            self.assertIn("v_customer.status = 'archived'", fn)
        self.assertIn("revoke all on function public.oria_commerce_customer_identity_update_v1", self.sql)
        self.assertIn("revoke all on function public.oria_commerce_customer_identity_delete_v1", self.sql)


if __name__ == "__main__":
    unittest.main()
