"""Offline contract tests for ORIA Commerce C2 CRM."""
from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
SERVICE_PATH = BACKEND / "app" / "services" / "oria_commerce_customers_service.py"
SQL_PATH = BACKEND / "oria_commerce_c2_customers.sql"
ROUTE_PATH = BACKEND / "app" / "route" / "oria_commerce_customers.py"
MAIN_PATH = BACKEND / "app" / "main.py"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

spec = importlib.util.spec_from_file_location("oria_commerce_customers_service_tested", SERVICE_PATH)
service = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = service
spec.loader.exec_module(service)

from app.services.oria_commerce_service import CommerceError  # noqa: E402


USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
CUSTOMER_ID = "22222222-2222-4222-8222-222222222222"


class FakeRpc:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        result = self.client.responses.get(self.name, {})
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(data=result)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.responses = {}

    def rpc(self, name, params):
        return FakeRpc(self, name, params)


class CustomerServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.crm = service.OriaCommerceCustomerService(self.client)

    def test_create_customer_is_business_scoped_and_trims_name(self):
        self.client.responses["oria_commerce_customer_create_v1"] = {
            "id": CUSTOMER_ID, "business_id": BUSINESS_ID, "display_name": "Awa",
        }
        result = self.crm.create_customer(USER_ID, BUSINESS_ID, {
            "display_name": " Awa ", "company_name": " Atelier ", "source_channel": "whatsapp",
        })
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_customer_create_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_business_id"], BUSINESS_ID)
        self.assertEqual(params["p_display_name"], "Awa")
        self.assertEqual(params["p_company_name"], " Atelier ")
        self.assertEqual(params["p_source_channel"], "whatsapp")
        self.assertEqual(result["id"], CUSTOMER_ID)

    def test_search_and_status_are_passed_to_tenant_scoped_rpc(self):
        self.client.responses["oria_commerce_customer_list_v1"] = [{"id": CUSTOMER_ID}]
        result = self.crm.list_customers(
            USER_ID, BUSINESS_ID, search=" Awa ", status="lead", limit=25, offset=50,
        )
        self.assertEqual(result, [{"id": CUSTOMER_ID}])
        self.assertEqual(self.client.calls[0], (
            "oria_commerce_customer_list_v1",
            {
                "p_user_id": USER_ID, "p_business_id": BUSINESS_ID, "p_search": "Awa",
                "p_status": "lead", "p_limit": 25, "p_offset": 50,
            },
        ))

    def test_empty_search_is_normalized_to_null(self):
        self.client.responses["oria_commerce_customer_list_v1"] = []
        self.crm.list_customers(USER_ID, BUSINESS_ID, search="  ", status=None, limit=10, offset=0)
        self.assertIsNone(self.client.calls[0][1]["p_search"])

    def test_customer_update_tracks_explicit_nulls_for_clearing_optional_fields(self):
        self.client.responses["oria_commerce_customer_update_v1"] = {"id": CUSTOMER_ID}
        self.crm.update_customer(USER_ID, BUSINESS_ID, CUSTOMER_ID, {"company_name": None, "notes": None})
        params = self.client.calls[0][1]
        self.assertFalse(params["p_set_display_name"])
        self.assertTrue(params["p_set_company_name"])
        self.assertIsNone(params["p_company_name"])
        self.assertTrue(params["p_set_notes"])
        self.assertIsNone(params["p_notes"])
        self.assertFalse(params["p_set_status"])

    def test_invalid_null_status_and_blank_name_are_rejected_before_rpc(self):
        for fields in ({"status": None}, {"status": "unknown"}, {"display_name": "  "}):
            with self.subTest(fields=fields):
                with self.assertRaises(CommerceError):
                    self.crm.update_customer(USER_ID, BUSINESS_ID, CUSTOMER_ID, fields)
        self.assertEqual(self.client.calls, [])

    def test_identity_normalization_preserves_display_and_normalizes_key(self):
        display, normalized = service.normalize_identity("email", " Contact@Example.COM ")
        self.assertEqual(display, "Contact@Example.COM")
        self.assertEqual(normalized, "contact@example.com")
        phone_display, phone_normalized = service.normalize_identity("phone", "+24106000000")
        self.assertEqual(phone_display, phone_normalized)
        handle_display, handle_normalized = service.normalize_identity("handle", "@ShopGab")
        self.assertEqual(handle_display, "@ShopGab")
        self.assertEqual(handle_normalized, "@shopgab")

    def test_identity_add_keeps_channel_context_and_display_value(self):
        self.client.responses["oria_commerce_customer_identity_add_v1"] = {"id": CUSTOMER_ID}
        self.crm.add_identity(
            USER_ID, BUSINESS_ID, CUSTOMER_ID, channel="whatsapp",
            identity_type="email", value="Contact@Example.COM", is_primary=True,
        )
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_customer_identity_add_v1")
        self.assertEqual(params["p_channel"], "whatsapp")
        self.assertEqual(params["p_identity_type"], "email")
        self.assertEqual(params["p_value"], "Contact@Example.COM")
        self.assertTrue(params["p_is_primary"])

    def test_channel_identities_are_not_merged_automatically(self):
        self.client.responses["oria_commerce_customer_identity_add_v1"] = {"id": CUSTOMER_ID}
        self.crm.add_identity(
            USER_ID, BUSINESS_ID, CUSTOMER_ID, channel="whatsapp",
            identity_type="phone", value="+24106000000", is_primary=False,
        )
        self.crm.add_identity(
            USER_ID, BUSINESS_ID, CUSTOMER_ID, channel="instagram",
            identity_type="phone", value="+24106000000", is_primary=False,
        )
        self.assertEqual(self.client.calls[0][1]["p_channel"], "whatsapp")
        self.assertEqual(self.client.calls[1][1]["p_channel"], "instagram")
        self.assertEqual(self.client.calls[0][1]["p_value"], self.client.calls[1][1]["p_value"])

    def test_invalid_identity_values_and_types_are_rejected_before_rpc(self):
        for identity_type, value in (
            ("email", "invalid"), ("phone", "06000000"), ("unknown", "some-id"),
        ):
            with self.subTest(identity_type=identity_type):
                with self.assertRaises(CommerceError):
                    self.crm.add_identity(
                        USER_ID, BUSINESS_ID, CUSTOMER_ID, channel="manual",
                        identity_type=identity_type, value=value, is_primary=False,
                    )
        self.assertEqual(self.client.calls, [])

    def test_activity_create_records_direction_channel_and_timestamp(self):
        self.client.responses["oria_commerce_customer_activity_create_v1"] = {"id": CUSTOMER_ID}
        self.crm.create_activity(USER_ID, BUSINESS_ID, CUSTOMER_ID, {
            "activity_type": "message", "channel": "whatsapp", "direction": "inbound",
            "subject": "Demande de prix", "content": "Bonjour, quel est le tarif ?",
        })
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_customer_activity_create_v1")
        self.assertEqual(params["p_direction"], "inbound")
        self.assertEqual(params["p_channel"], "whatsapp")
        self.assertEqual(params["p_subject"], "Demande de prix")
        self.assertIsNone(params["p_occurred_at"])

    def test_activity_requires_subject_or_content_and_valid_direction(self):
        with self.assertRaises(CommerceError):
            self.crm.create_activity(USER_ID, BUSINESS_ID, CUSTOMER_ID, {
                "activity_type": "note", "subject": " ", "content": None,
            })
        with self.assertRaises(CommerceError):
            self.crm.create_activity(USER_ID, BUSINESS_ID, CUSTOMER_ID, {
                "activity_type": "note", "direction": "sideways", "content": "Note",
            })
        self.assertEqual(self.client.calls, [])

    def test_invalid_ids_are_rejected_before_rpc(self):
        with self.assertRaises(CommerceError):
            self.crm.get_customer(USER_ID, BUSINESS_ID, "not-a-uuid")
        self.assertEqual(self.client.calls, [])

    def test_sqlstate_mapping_and_invalid_rpc_result(self):
        class Denied(Exception):
            code = "42501"

        self.client.responses["oria_commerce_customer_list_v1"] = Denied("denied")
        with self.assertRaises(CommerceError) as caught:
            self.crm.list_customers(USER_ID, BUSINESS_ID, search=None, status=None, limit=10, offset=0)
        self.assertEqual(caught.exception.status_code, 403)

        self.client.responses["oria_commerce_customer_list_v1"] = None
        with self.assertRaises(CommerceError) as caught:
            self.crm.list_customers(USER_ID, BUSINESS_ID, search=None, status=None, limit=10, offset=0)
        self.assertEqual(caught.exception.status_code, 503)


class CustomerSqlContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = SQL_PATH.read_text(encoding="utf-8").lower()
        cls.route = ROUTE_PATH.read_text(encoding="utf-8")
        cls.main = MAIN_PATH.read_text(encoding="utf-8")

    def function(self, name):
        match = re.search(
            rf"create or replace function public\.{re.escape(name)}\b(.*?)\$function\$;",
            self.sql,
            re.DOTALL,
        )
        self.assertIsNotNone(match, f"Function missing: {name}")
        return match.group(1)

    def test_all_crm_tables_have_rls_and_no_direct_api_or_service_role_table_access(self):
        for table in ("customers", "customer_identities", "customer_activities"):
            qualified = f"public.oria_commerce_{table}"
            self.assertIn(f"alter table {qualified} enable row level security", self.sql)
            self.assertIn(
                f"revoke all on table {qualified} from public, anon, authenticated, service_role",
                self.sql,
            )

    def test_every_rpc_is_security_definer_fixed_search_path_and_service_role_only(self):
        signatures = {
            "oria_commerce_customer_create_v1": "uuid,uuid,text,text,text,text",
            "oria_commerce_customer_list_v1": "uuid,uuid,text,text,integer,integer",
            "oria_commerce_customer_get_v1": "uuid,uuid,uuid",
            "oria_commerce_customer_update_v1": "uuid,uuid,uuid,boolean,text,boolean,text,boolean,text,boolean,text",
            "oria_commerce_customer_identity_add_v1": "uuid,uuid,uuid,text,text,text,boolean",
            "oria_commerce_customer_activities_list_v1": "uuid,uuid,uuid,integer,integer",
            "oria_commerce_customer_activity_create_v1": "uuid,uuid,uuid,text,text,text,text,text,timestamptz",
        }
        for name, signature in signatures.items():
            body = self.function(name)
            self.assertIn("security definer", body)
            self.assertRegex(body, r"set search_path\s*=\s*pg_catalog, public")
            self.assertIn(f"revoke all on function public.{name}({signature}) from public, anon, authenticated", self.sql)
            self.assertIn(f"grant execute on function public.{name}({signature}) to service_role", self.sql)

    def test_tenant_composite_foreign_keys_prevent_cross_business_links(self):
        self.assertIn("unique (id, business_id)", self.sql)
        self.assertIn("foreign key (customer_id, business_id)", self.sql)
        self.assertGreaterEqual(self.sql.count("references public.oria_commerce_customers(id, business_id)"), 2)
        for name in (
            "oria_commerce_customer_list_v1",
            "oria_commerce_customer_get_v1",
            "oria_commerce_customer_activities_list_v1",
        ):
            body = self.function(name)
            self.assertIn("m.business_id = p_business_id", body)
            self.assertIn("m.user_id = p_user_id", body)

    def test_writes_require_active_non_reader_membership_and_non_archived_business(self):
        for name in (
            "oria_commerce_customer_create_v1",
            "oria_commerce_customer_update_v1",
            "oria_commerce_customer_identity_add_v1",
            "oria_commerce_customer_activity_create_v1",
        ):
            body = self.function(name)
            self.assertIn("m.business_id = p_business_id", body)
            self.assertIn("m.user_id = p_user_id", body)
            self.assertIn("m.status = 'active'", body)
            self.assertIn("v_role not in ('owner', 'admin', 'operator')", body)
            self.assertIn("archived_at is not null", body)

    def test_channel_scoped_identities_do_not_merge_identical_contacts_across_channels(self):
        self.assertIn(
            "unique (business_id, channel, identity_type, value_normalized)",
            self.sql,
        )
        self.assertIn("where is_primary = true", self.sql)
        self.assertIn("identifiers across channels are never auto-merged", self.sql)

    def test_phone_identity_regex_uses_postgresql_literal_plus_character_class(self):
        self.assertIn("v_normalized !~ '^[+][1-9]", self.sql)
        self.assertNotIn("v_normalized !~ '^+[1-9]", self.sql)
        self.assertIn("v_normalized !~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+
    def test_activity_history_is_tenant_scoped_and_paged(self):
        body = self.function("oria_commerce_customer_activities_list_v1")
        self.assertIn("limit p_limit offset p_offset", body)
        self.assertIn("a.business_id = p_business_id", body)
        self.assertIn("a.customer_id = p_customer_id", body)
        create = self.function("oria_commerce_customer_activity_create_v1")
        self.assertIn("p_direction not in ('inbound', 'outbound', 'internal')", create)
        self.assertIn("created_by_user_id", create)

    def test_routes_use_verified_bearer_identity_and_main_registers_router(self):
        self.assertIn("verify_supabase_access_token(supabase, authorization)", self.route)
        self.assertIn('prefix="/commerce"', self.route)
        self.assertIn("Depends(authenticated_user)", self.route)
        self.assertNotRegex(self.route, r"user_id\s*:\s*str\s*=\s*Field")
        self.assertIn('@field_validator("occurred_at")', self.route)
        self.assertIn("value.utcoffset() is None", self.route)
        self.assertIn("oria_commerce_customers_router", self.main)

    def test_c2_migration_is_additive_and_does_not_touch_existing_modules(self):
        self.assertTrue(self.sql.startswith("-- oria commerce c2"))
        self.assertNotIn("drop table", self.sql)
        self.assertNotIn("drop column", self.sql)
        self.assertNotIn("oria_collab_", self.sql)
        self.assertNotIn("oria_assistant_", self.sql)


if __name__ == "__main__":
    unittest.main()
", self.sql)

    def test_activity_history_is_tenant_scoped_and_paged(self):
        body = self.function("oria_commerce_customer_activities_list_v1")
        self.assertIn("limit p_limit offset p_offset", body)
        self.assertIn("a.business_id = p_business_id", body)
        self.assertIn("a.customer_id = p_customer_id", body)
        create = self.function("oria_commerce_customer_activity_create_v1")
        self.assertIn("p_direction not in ('inbound', 'outbound', 'internal')", create)
        self.assertIn("created_by_user_id", create)

    def test_routes_use_verified_bearer_identity_and_main_registers_router(self):
        self.assertIn("verify_supabase_access_token(supabase, authorization)", self.route)
        self.assertIn('prefix="/commerce"', self.route)
        self.assertIn("Depends(authenticated_user)", self.route)
        self.assertNotRegex(self.route, r"user_id\s*:\s*str\s*=\s*Field")
        self.assertIn('@field_validator("occurred_at")', self.route)
        self.assertIn("value.utcoffset() is None", self.route)
        self.assertIn("oria_commerce_customers_router", self.main)

    def test_c2_migration_is_additive_and_does_not_touch_existing_modules(self):
        self.assertTrue(self.sql.startswith("-- oria commerce c2"))
        self.assertNotIn("drop table", self.sql)
        self.assertNotIn("drop column", self.sql)
        self.assertNotIn("oria_collab_", self.sql)
        self.assertNotIn("oria_assistant_", self.sql)


if __name__ == "__main__":
    unittest.main()
