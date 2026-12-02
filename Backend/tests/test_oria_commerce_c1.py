"""Offline tests for ORIA Commerce C1 service and SQL contracts."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import importlib.util
import re
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from uuid import UUID
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
SERVICE_PATH = BACKEND / "app" / "services" / "oria_commerce_service.py"
SQL_PATH = BACKEND / "oria_commerce_c1_foundation.sql"
ROUTE_PATH = BACKEND / "app" / "route" / "oria_commerce.py"

spec = importlib.util.spec_from_file_location("oria_commerce_service_tested", SERVICE_PATH)
service = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = service
spec.loader.exec_module(service)

UID = "12121212-1212-4212-8212-121212121212"
BID = "11111111-1111-4111-8111-111111111111"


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
        self.calls, self.responses = [], {}

    def rpc(self, name, params):
        return FakeRpc(self, name, params)


class FakeAuth:
    def __init__(self, user=None, fail=False):
        self.user, self.fail = user, fail

    def get_user(self, token):
        if self.fail:
            raise RuntimeError("invalid")
        return SimpleNamespace(user=self.user)


class CommerceServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.commerce = service.OriaCommerceService(self.client)

    def test_business_create_uses_verified_identity_and_normalizes_fields(self):
        self.client.responses["oria_commerce_create_business_v1"] = {"id": BID, "role": "owner"}
        result = self.commerce.create_business(UID, {
            "name": " Atelier ", "country_code": "ga", "currency": "xaf",
            "timezone": "Africa/Libreville",
        })
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_create_business_v1")
        self.assertEqual(params["p_user_id"], UID)
        self.assertEqual(params["p_name"], "Atelier")
        self.assertEqual(params["p_country_code"], "GA")
        self.assertEqual(params["p_currency"], "XAF")
        self.assertEqual(result["role"], "owner")

    def test_business_and_member_lists_are_tenant_scoped(self):
        self.client.responses["oria_commerce_list_businesses_v1"] = [{"id": BID}]
        self.client.responses["oria_commerce_list_members_v1"] = [{"id": UID}]
        self.assertEqual(self.commerce.list_businesses(UID), [{"id": BID}])
        self.assertEqual(self.commerce.list_members(UID, BID), [{"id": UID}])
        self.assertEqual(self.client.calls[0][1], {"p_user_id": UID})
        self.assertEqual(self.client.calls[1][1], {"p_user_id": UID, "p_business_id": BID})

    def test_invitation_secret_is_hashed_and_returned_once(self):
        self.client.responses["oria_commerce_issue_invitation_v1"] = {
            "id": BID, "status": "pending", "contact_normalized": "person@example.com",
        }
        result = self.commerce.issue_invitation(
            UID, BID, contact_type="email", contact=" Person@Example.com ",
            role="reader", expires_in_seconds=604800,
        )
        params = self.client.calls[0][1]
        self.assertEqual(params["p_contact_normalized"], "person@example.com")
        self.assertEqual(params["p_secret_sha256"], hashlib.sha256(result["secret"].encode()).hexdigest())
        self.assertNotIn(result["secret"], str(params))
        self.assertNotIn("secret_sha256", result["invitation"])

    def test_owner_cannot_be_assigned_to_an_invitation_or_member(self):
        with self.assertRaises(service.CommerceError):
            self.commerce.issue_invitation(UID, BID, contact_type="email", contact="x@example.com",
                                           role="owner", expires_in_seconds=604800)
        with self.assertRaises(service.CommerceError):
            self.commerce.update_member(UID, BID, UID, role="owner", status=None)
        self.assertEqual(self.client.calls, [])

    def test_acceptance_hashes_secret_and_maps_expiration(self):
        secret = "z" * 43
        self.client.responses["oria_commerce_accept_invitation_v1"] = {"status": "accepted"}
        self.commerce.accept_invitation(UID, secret)
        params = self.client.calls[0][1]
        self.assertEqual(params["p_secret_sha256"], hashlib.sha256(secret.encode()).hexdigest())
        self.assertNotIn(secret, str(params))
        self.client.responses["oria_commerce_accept_invitation_v1"] = {"status": "expired"}
        with self.assertRaises(service.CommerceError) as caught:
            self.commerce.accept_invitation(UID, secret)
        self.assertEqual(caught.exception.status_code, 410)

    def test_external_tenant_denial_and_duplicate_conflict(self):
        class DbError(Exception):
            code = "42501"
        self.client.responses["oria_commerce_get_context_v1"] = DbError("denied")
        with self.assertRaises(service.CommerceError) as caught:
            self.commerce.get_context(UID, BID)
        self.assertEqual(caught.exception.status_code, 403)
        class Duplicate(Exception):
            code = "23505"
        self.client.responses["oria_commerce_issue_invitation_v1"] = Duplicate("duplicate")
        with self.assertRaises(service.CommerceError) as caught:
            self.commerce.issue_invitation(UID, BID, contact_type="phone", contact="+24106000000",
                                           role="reader", expires_in_seconds=604800)
        self.assertEqual(caught.exception.status_code, 409)

    def test_invalid_identity_is_rejected_before_rpc(self):
        with self.assertRaises(service.CommerceError):
            self.commerce.list_businesses("not-a-uuid")
        self.assertEqual(self.client.calls, [])

    def test_missing_or_invalid_auth_is_rejected(self):
        fake = SimpleNamespace(auth=FakeAuth())
        for header in (None, "", "Basic token", "Bearer "):
            with self.subTest(header=header):
                with self.assertRaises(service.CommerceAuthenticationError):
                    service.verify_supabase_access_token(fake, header)
        fake.auth = FakeAuth(fail=True)
        with self.assertRaises(service.CommerceAuthenticationError):
            service.verify_supabase_access_token(fake, "Bearer invalid")

    def test_identity_is_taken_from_verified_auth_user(self):
        fake = SimpleNamespace(auth=FakeAuth(user=SimpleNamespace(id=UID)))
        self.assertEqual(service.verify_supabase_access_token(fake, "Bearer valid"), UID)


class CommerceSqlContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = SQL_PATH.read_text(encoding="utf-8").lower()
        cls.route = ROUTE_PATH.read_text(encoding="utf-8")

    def function(self, name):
        match = re.search(rf"create or replace function public\.{re.escape(name)}\b(.*?)\$function\$;",
                          self.sql, re.DOTALL)
        self.assertIsNotNone(match, f"Function missing: {name}")
        return match.group(1)

    def test_rls_and_table_acl(self):
        for table in ("businesses", "members", "invitations"):
            qualified = f"public.oria_commerce_{table}"
            self.assertIn(f"alter table {qualified} enable row level security", self.sql)
            self.assertIn(f"revoke all on table {qualified} from public, anon, authenticated, service_role", self.sql)

    def test_rpc_acl_security_definer_and_fixed_search_path(self):
        names = (
            "oria_commerce_create_business_v1", "oria_commerce_list_businesses_v1",
            "oria_commerce_get_context_v1", "oria_commerce_list_members_v1",
            "oria_commerce_issue_invitation_v1", "oria_commerce_accept_invitation_v1",
            "oria_commerce_revoke_invitation_v1", "oria_commerce_update_member_v1",
            "oria_commerce_archive_business_v1",
        )
        for name in names:
            body = self.function(name)
            self.assertIn("security definer", body)
            self.assertRegex(body, r"set search_path\s*=\s*pg_catalog, public")
            self.assertRegex(self.sql, rf"grant execute on function public\.{name}\(")
            self.assertRegex(self.sql, rf"revoke all on function public\.{name}\(")

    def test_atomic_owner_and_unique_active_owner(self):
        create = self.function("oria_commerce_create_business_v1")
        self.assertIn("insert into public.oria_commerce_businesses", create)
        self.assertIn("insert into public.oria_commerce_members", create)
        self.assertIn("'owner', 'active'", create)
        self.assertIn("where role = 'owner' and status = 'active'", self.sql)

    def test_tenant_scope_and_archived_business_guards(self):
        for name in ("oria_commerce_issue_invitation_v1", "oria_commerce_revoke_invitation_v1",
                     "oria_commerce_update_member_v1"):
            body = self.function(name)
            self.assertIn("m.business_id = p_business_id", body)
            self.assertIn("m.user_id = p_user_id", body)
            self.assertIn("archived_at is not null", body)
        context = self.function("oria_commerce_get_context_v1")
        self.assertIn("m.user_id = p_user_id", context)
        self.assertIn("b.id = p_business_id", context)
        members = self.function("oria_commerce_list_members_v1")
        self.assertIn("actor.business_id = p_business_id", members)
        self.assertIn("actor.user_id = p_user_id", members)

    def test_invitation_expiry_revocation_hash_and_confirmed_contacts(self):
        accept = self.function("oria_commerce_accept_invitation_v1")
        self.assertIn("secret_sha256 = p_secret_sha256", accept)
        self.assertIn("expires_at <= clock_timestamp()", accept)
        self.assertIn("status = 'expired'", accept)
        self.assertIn("status = 'accepted'", accept)
        self.assertIn("for update", accept)
        self.assertIn("email_confirmed_at is null", accept)
        self.assertIn("phone_confirmed_at is null", accept)
        self.assertIn("one_pending_contact_idx", self.sql)
        self.assertIn("secret_sha256_uidx", self.sql)
        self.assertIn("where status = 'pending'", self.sql)
        self.assertIn("contact_normalized ~ '^[+][1-9]", self.sql)
        self.assertIn("v_contact !~ '^[+][1-9]", self.sql)
        self.assertNotIn(r"'^\\+[1-9]", self.sql)
        self.assertIn("role in ('admin', 'operator', 'reader')", self.sql)
        issue = self.function("oria_commerce_issue_invitation_v1")
        response = issue.split("return jsonb_build_object", 1)[1]
        self.assertNotRegex(response, r"'secret_sha256'\s*,")
        self.assertIn("expires_at <= now()", issue)
        self.assertIn("set status = 'expired'", issue)
        self.assertNotIn("oria_collab_workspaces", self.sql)

    def test_routes_require_auth_and_include_core_operations(self):
        self.assertIn("verify_supabase_access_token(supabase, authorization)", self.route)
        self.assertIn("Depends(authenticated_user)", self.route)
        self.assertIn('prefix="/commerce"', self.route)
        for fragment in ("/businesses", "/members", "/invitations/accept", "/archive"):
            self.assertIn(fragment, self.route)
        self.assertNotIn("user_id: str = Field", self.route)

    def test_acceptance_locks_business_before_invitation_and_revalidates(self):
        """Static SQL order contract only; this does not prove deadlock freedom."""
        accept = self.function("oria_commerce_accept_invitation_v1")
        read_key = accept.index("select i.id, i.business_id")
        business_lock = accept.index("select * into v_business", read_key)
        invitation_lock = accept.index("select * into v_invitation", business_lock)
        self.assertNotIn("for update", accept[read_key:business_lock])
        self.assertIn("for update", accept[business_lock:invitation_lock])
        self.assertIn("for update", accept[invitation_lock:])
        self.assertIn("v_invitation.business_id is distinct from v_business_id", accept)
        self.assertIn("v_invitation.secret_sha256 is distinct from p_secret_sha256", accept)
        self.assertGreater(accept.index("if v_invitation.status <> 'pending'"), invitation_lock)
        self.assertGreater(accept.index("if v_invitation.expires_at <= clock_timestamp()"), invitation_lock)

    def test_archive_requires_exact_active_business_owner(self):
        archive = self.function("oria_commerce_archive_business_v1")
        self.assertIn("p_user_id is distinct from v_business.owner_user_id", archive)
        self.assertIn("m.business_id = v_business.id", archive)
        self.assertIn("m.user_id = v_business.owner_user_id", archive)
        self.assertIn("m.role = 'owner'", archive)
        self.assertIn("m.status = 'active'", archive)
        self.assertIn("if v_business.archived_at is null", archive)
        self.assertIn("archived_at = now()", archive)
        self.assertNotIn("delete from", archive)
    def test_archive_retains_business_data(self):
        archive = self.function("oria_commerce_archive_business_v1")
        self.assertIn("archived_at = now()", archive)
        self.assertNotIn("delete from", archive)


PG_TEST_DSN = os.getenv("ORIA_COMMERCE_TEST_DATABASE_URL")
PG_TEST_OWNER_ID = os.getenv("ORIA_COMMERCE_TEST_OWNER_USER_ID")
PG_TEST_INVITEE_ID = os.getenv("ORIA_COMMERCE_TEST_INVITEE_USER_ID")
PG_TEST_ISOLATED = os.getenv("ORIA_COMMERCE_TEST_DATABASE_ISOLATED") == "1"


@unittest.skipUnless(
    PG_TEST_DSN and PG_TEST_OWNER_ID and PG_TEST_INVITEE_ID and PG_TEST_ISOLATED,
    "requires an explicitly isolated local PostgreSQL database with C1 schema and auth users",
)
class CommercePostgreSQLRaceIntegrationTests(unittest.TestCase):
    """Real revoke/accept race; requires a disposable local PostgreSQL C1 fixture."""

    @classmethod
    def setUpClass(cls):
        if urlparse(PG_TEST_DSN).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise unittest.SkipTest("integration test only connects to loopback PostgreSQL")
        import psycopg2
        cls.psycopg2 = psycopg2
        cls.owner_id = str(UUID(PG_TEST_OWNER_ID))
        cls.invitee_id = str(UUID(PG_TEST_INVITEE_ID))

    @classmethod
    def connect(cls):
        connection = cls.psycopg2.connect(PG_TEST_DSN, connect_timeout=5)
        connection.autocommit = True
        return connection

    @staticmethod
    def payload(value):
        return json.loads(value) if isinstance(value, str) else value

    def test_accept_and_revoke_race_serializes_without_deadlock(self):
        business_id = None
        try:
            connection = self.connect()
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "select email, email_confirmed_at from auth.users where id = %s::uuid",
                        (self.invitee_id,),
                    )
                    user = cursor.fetchone()
                    if not user or not user[0] or not user[1]:
                        self.skipTest("invitee fixture must have a confirmed email in auth.users")
                    cursor.execute(
                        "select public.oria_commerce_create_business_v1(%s::uuid,%s,%s,%s,%s,%s,%s,%s)",
                        (self.owner_id, "C1 race " + secrets.token_hex(6), None, None, None,
                         "GA", "XAF", "Africa/Libreville"),
                    )
                    business = self.payload(cursor.fetchone()[0])
                    business_id = str(business["id"])
                    digest = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
                    cursor.execute(
                        "select public.oria_commerce_issue_invitation_v1(%s::uuid,%s::uuid,%s,%s,%s,%s,%s)",
                        (self.owner_id, business_id, "email", user[0].strip().lower(),
                         digest, "reader", 3600),
                    )
                    invitation = self.payload(cursor.fetchone()[0])
                    invitation_id = str(invitation["id"])
            finally:
                connection.close()

            barrier = threading.Barrier(2)

            def race(operation):
                connection = self.connect()
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("set statement_timeout = '8s'")
                        barrier.wait(timeout=5)
                        try:
                            if operation == "accept":
                                cursor.execute(
                                    "select public.oria_commerce_accept_invitation_v1(%s::uuid,%s)",
                                    (self.invitee_id, digest),
                                )
                            else:
                                cursor.execute(
                                    "select public.oria_commerce_revoke_invitation_v1(%s::uuid,%s::uuid,%s::uuid)",
                                    (self.owner_id, business_id, invitation_id),
                                )
                            return self.payload(cursor.fetchone()[0])["status"]
                        except self.psycopg2.Error as exc:
                            if exc.pgcode == "23505":
                                return "conflict"
                            raise
                finally:
                    connection.close()

            with ThreadPoolExecutor(max_workers=2) as pool:
                accept_result = pool.submit(race, "accept")
                revoke_result = pool.submit(race, "revoke")
                outcomes = [accept_result.result(timeout=12), revoke_result.result(timeout=12)]
            self.assertCountEqual(
                outcomes,
                ["accepted", "conflict"] if "accepted" in outcomes else ["revoked", "conflict"],
            )

            connection = self.connect()
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "select status from public.oria_commerce_invitations where id = %s::uuid",
                        (invitation_id,),
                    )
                    status = cursor.fetchone()[0]
                    self.assertIn(status, {"accepted", "revoked"})
                    cursor.execute(
                        "select count(*) from public.oria_commerce_members where business_id = %s::uuid and user_id = %s::uuid",
                        (business_id, self.invitee_id),
                    )
                    member_count = cursor.fetchone()[0]
                    self.assertEqual(member_count, 1 if status == "accepted" else 0)
            finally:
                connection.close()
        finally:
            if business_id is not None:
                connection = self.connect()
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("delete from public.oria_commerce_invitations where business_id = %s::uuid", (business_id,))
                        cursor.execute("delete from public.oria_commerce_members where business_id = %s::uuid", (business_id,))
                        cursor.execute("delete from public.oria_commerce_businesses where id = %s::uuid", (business_id,))
                finally:
                    connection.close()

if __name__ == "__main__":
    unittest.main()