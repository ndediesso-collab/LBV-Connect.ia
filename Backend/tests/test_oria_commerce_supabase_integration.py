"""Opt-in HTTP-to-Supabase integration test for an isolated ORIA C1 project.

This test requires dedicated Supabase test users carrying the server-managed
app_metadata keys ``oria_commerce_test=true`` and
``oria_commerce_test_project_ref=<test project ref>``. It deliberately keeps
the created business archived as an auditable test record; it never sends
invitations by email or phone.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID, uuid4

import pytest


BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


REQUIRED_ENV = (
    "ORIA_COMMERCE_TEST_SUPABASE_URL",
    "ORIA_COMMERCE_TEST_SUPABASE_SERVICE_ROLE_KEY",
    "ORIA_COMMERCE_TEST_PROJECT_REF",
    "ORIA_COMMERCE_PRODUCTION_PROJECT_REF",
    "ORIA_COMMERCE_TEST_OWNER_ACCESS_TOKEN",
    "ORIA_COMMERCE_TEST_OWNER_USER_ID",
    "ORIA_COMMERCE_TEST_INVITEE_ACCESS_TOKEN",
    "ORIA_COMMERCE_TEST_INVITEE_USER_ID",
)


def _test_configuration() -> dict[str, str]:
    if os.getenv("ORIA_COMMERCE_TEST_SUPABASE_ISOLATED") != "1":
        pytest.skip("requires ORIA_COMMERCE_TEST_SUPABASE_ISOLATED=1")
    missing = [name for name in REQUIRED_ENV if not os.getenv(name, "").strip()]
    if missing:
        pytest.skip("requires dedicated ORIA C1 test configuration: " + ", ".join(missing))
    return {name: os.environ[name].strip() for name in REQUIRED_ENV}


def _expect_status(response, expected: int) -> None:
    # Do not include response bodies here: invitation responses contain a
    # one-time secret that must not appear in test output.
    assert response.status_code == expected, (
        f"expected HTTP {expected}, received HTTP {response.status_code}"
    )


def test_c1_http_supabase_lifecycle_uses_dedicated_test_accounts(monkeypatch):
    config = _test_configuration()
    test_ref = config["ORIA_COMMERCE_TEST_PROJECT_REF"]
    production_ref = config["ORIA_COMMERCE_PRODUCTION_PROJECT_REF"]
    test_url = config["ORIA_COMMERCE_TEST_SUPABASE_URL"]
    parsed_url = urlparse(test_url)

    # Require an explicit project identity and an HTTPS Supabase project host.
    # The production project ref is required separately, and must never match.
    assert re.fullmatch(r"[a-z0-9]{20}", test_ref), "invalid test project ref"
    assert re.fullmatch(r"[a-z0-9]{20}", production_ref), "invalid production project ref"
    assert test_ref != production_ref, "refusing to mutate the production project"
    assert parsed_url.scheme == "https" and parsed_url.hostname == f"{test_ref}.supabase.co"
    assert parsed_url.path in {"", "/"} and not parsed_url.query and not parsed_url.fragment
    configured_url = os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").strip()
    if configured_url and urlparse(configured_url).hostname == parsed_url.hostname:
        pytest.fail("test project matches the configured application Supabase project")

    owner_id = str(UUID(config["ORIA_COMMERCE_TEST_OWNER_USER_ID"]))
    invitee_id = str(UUID(config["ORIA_COMMERCE_TEST_INVITEE_USER_ID"]))
    assert owner_id != invitee_id, "owner and invitee must be separate dedicated test accounts"

    # Set only this process's Supabase configuration before importing the
    # route module, whose core client is otherwise initialized from the app env.
    monkeypatch.setenv("NEXT_PUBLIC_SUPABASE_URL", test_url)
    monkeypatch.setenv(
        "SUPABASE_SERVICE_ROLE_KEY",
        config["ORIA_COMMERCE_TEST_SUPABASE_SERVICE_ROLE_KEY"],
    )

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from supabase import create_client

    from app.route import oria_commerce as commerce_routes
    from app.route import oria_commerce_customers as customer_routes
    from app.services.oria_commerce_service import OriaCommerceService
    from app.services.oria_commerce_customers_service import OriaCommerceCustomerService

    test_supabase = create_client(
        test_url,
        config["ORIA_COMMERCE_TEST_SUPABASE_SERVICE_ROLE_KEY"],
    )

    # Verify both JWTs against Supabase and require server-managed test markers
    # before any Commerce RPC can create or change data.
    owner = test_supabase.auth.get_user(
        config["ORIA_COMMERCE_TEST_OWNER_ACCESS_TOKEN"]
    ).user
    invitee = test_supabase.auth.get_user(
        config["ORIA_COMMERCE_TEST_INVITEE_ACCESS_TOKEN"]
    ).user
    assert str(UUID(str(owner.id))) == owner_id, "owner JWT identity mismatch"
    assert str(UUID(str(invitee.id))) == invitee_id, "invitee JWT identity mismatch"
    for label, user in (("owner", owner), ("invitee", invitee)):
        metadata = getattr(user, "app_metadata", None) or {}
        assert metadata.get("oria_commerce_test") is True, f"{label} is not marked as a test account"
        assert metadata.get("oria_commerce_test_project_ref") == test_ref, (
            f"{label} test-account marker does not match the isolated project"
        )
        assert getattr(user, "email_confirmed_at", None), f"{label} test email must be confirmed"
    invitee_email = (getattr(invitee, "email", None) or "").strip().lower()
    assert invitee_email, "dedicated invitee account must have a confirmed email"

    monkeypatch.setattr(commerce_routes, "supabase", test_supabase)
    monkeypatch.setattr(commerce_routes, "commerce_service", OriaCommerceService(test_supabase))
    monkeypatch.setattr(customer_routes, "supabase", test_supabase)
    monkeypatch.setattr(
        customer_routes,
        "customer_service",
        OriaCommerceCustomerService(test_supabase),
    )
    app = FastAPI()
    app.include_router(commerce_routes.router)
    app.include_router(customer_routes.router)

    owner_headers = {
        "Authorization": "Bearer " + config["ORIA_COMMERCE_TEST_OWNER_ACCESS_TOKEN"]
    }
    invitee_headers = {
        "Authorization": "Bearer " + config["ORIA_COMMERCE_TEST_INVITEE_ACCESS_TOKEN"]
    }

    with TestClient(app) as http:
        created_response = http.post(
            "/commerce/businesses",
            headers=owner_headers,
            json={
                "name": "ORIA C1 TEST " + uuid4().hex,
                "country_code": "GA",
                "currency": "XAF",
                "timezone": "Africa/Libreville",
            },
        )
        _expect_status(created_response, 201)
        business = created_response.json()
        business_id = str(UUID(business["id"]))
        assert str(UUID(business["owner_user_id"])) == owner_id
        assert business["role"] == "owner"
        assert business["membership_status"] == "active"

        listed = http.get("/commerce/businesses", headers=owner_headers)
        _expect_status(listed, 200)
        assert any(row["id"] == business_id for row in listed.json()["businesses"])

        context = http.get(f"/commerce/businesses/{business_id}", headers=owner_headers)
        _expect_status(context, 200)
        assert context.json()["member"]["role"] == "owner"
        members = http.get(
            f"/commerce/businesses/{business_id}/members", headers=owner_headers
        )
        _expect_status(members, 200)
        owner_member = next(row for row in members.json()["members"] if row["user_id"] == owner_id)
        assert owner_member["role"] == "owner" and owner_member["status"] == "active"

        issued = http.post(
            f"/commerce/businesses/{business_id}/invitations",
            headers=owner_headers,
            json={
                "contact_type": "email",
                "contact": invitee_email,
                "role": "operator",
                "expires_in_seconds": 3600,
            },
        )
        _expect_status(issued, 201)
        issued_payload = issued.json()
        invitation = issued_payload["invitation"]
        invitation_secret = issued_payload["secret"]
        assert invitation["status"] == "pending" and invitation["role"] == "operator"
        assert "secret_sha256" not in invitation

        accepted = http.post(
            "/commerce/invitations/accept",
            headers=invitee_headers,
            json={"secret": invitation_secret},
        )
        _expect_status(accepted, 200)
        assert accepted.json()["status"] == "accepted"
        assert accepted.json()["member"]["user_id"] == invitee_id
        assert accepted.json()["member"]["role"] == "operator"

        invitee_context = http.get(
            f"/commerce/businesses/{business_id}", headers=invitee_headers
        )
        _expect_status(invitee_context, 200)
        assert invitee_context.json()["member"]["role"] == "operator"
        invitee_member_id = accepted.json()["member"]["id"]

        promoted = http.patch(
            f"/commerce/businesses/{business_id}/members/{invitee_member_id}",
            headers=owner_headers,
            json={"role": "admin"},
        )
        _expect_status(promoted, 200)
        assert promoted.json()["role"] == "admin"
        demoted = http.patch(
            f"/commerce/businesses/{business_id}/members/{invitee_member_id}",
            headers=owner_headers,
            json={"role": "reader"},
        )
        _expect_status(demoted, 200)
        assert demoted.json()["role"] == "reader"

        # C2: create and read a CRM customer with channel-specific identities.
        created_customer = http.post(
            f"/commerce/businesses/{business_id}/customers",
            headers=owner_headers,
            json={
                "display_name": "ORIA C2 TEST " + uuid4().hex,
                "company_name": "Atelier de test",
                "notes": "Client créé par le test HTTP isolé",
                "source_channel": "web",
            },
        )
        _expect_status(created_customer, 201)
        customer = created_customer.json()["customer"]
        customer_id = str(UUID(customer["id"]))
        assert customer["business_id"] == business_id
        assert customer["status"] == "lead"

        for channel in ("whatsapp", "instagram"):
            identity = http.post(
                f"/commerce/businesses/{business_id}/customers/{customer_id}/identities",
                headers=owner_headers,
                json={
                    "channel": channel,
                    "identity_type": "phone",
                    "value": "+24106000010",
                    "is_primary": channel == "whatsapp",
                },
            )
            _expect_status(identity, 201)
            assert identity.json()["identity"]["channel"] == channel

        email_identity = http.post(
            f"/commerce/businesses/{business_id}/customers/{customer_id}/identities",
            headers=owner_headers,
            json={
                "channel": "web",
                "identity_type": "email",
                "value": "Client.C2@example.com",
                "is_primary": True,
            },
        )
        _expect_status(email_identity, 201)
        assert email_identity.json()["identity"]["value_normalized"] == "client.c2@example.com"

        customer_detail = http.get(
            f"/commerce/businesses/{business_id}/customers/{customer_id}",
            headers=owner_headers,
        )
        _expect_status(customer_detail, 200)
        identities = customer_detail.json()["identities"]
        assert len(identities) == 3
        assert {row["channel"] for row in identities} == {"whatsapp", "instagram", "web"}

        customer_search = http.get(
            f"/commerce/businesses/{business_id}/customers",
            headers=owner_headers,
            params={"search": "+24106000010", "status": "lead"},
        )
        _expect_status(customer_search, 200)
        assert any(row["id"] == customer_id for row in customer_search.json()["customers"])

        activity = http.post(
            f"/commerce/businesses/{business_id}/customers/{customer_id}/activities",
            headers=owner_headers,
            json={
                "activity_type": "message",
                "channel": "whatsapp",
                "direction": "inbound",
                "subject": "Demande de tarif",
                "content": "Bonjour, pouvez-vous m'envoyer votre catalogue ?",
                "occurred_at": "2026-12-02T11:30:00+01:00",
            },
        )
        _expect_status(activity, 201)
        assert activity.json()["activity"]["direction"] == "inbound"

        status_update = http.patch(
            f"/commerce/businesses/{business_id}/customers/{customer_id}",
            headers=owner_headers,
            json={"status": "customer"},
        )
        _expect_status(status_update, 200)
        assert status_update.json()["customer"]["status"] == "customer"

        timeline = http.get(
            f"/commerce/businesses/{business_id}/customers/{customer_id}/activities",
            headers=owner_headers,
        )
        _expect_status(timeline, 200)
        assert len(timeline.json()["activities"]) == 3

        reader_customers = http.get(
            f"/commerce/businesses/{business_id}/customers",
            headers=invitee_headers,
        )
        _expect_status(reader_customers, 200)
        assert any(row["id"] == customer_id for row in reader_customers.json()["customers"])

        reader_write = http.post(
            f"/commerce/businesses/{business_id}/customers",
            headers=invitee_headers,
            json={"display_name": "Reader forbidden write", "source_channel": "manual"},
        )
        _expect_status(reader_write, 403)

        pending_for_revocation = http.post(
            f"/commerce/businesses/{business_id}/invitations",
            headers=owner_headers,
            json={
                "contact_type": "email",
                "contact": f"oria-c1-revocation-{uuid4().hex}@example.invalid",
                "role": "reader",
                "expires_in_seconds": 3600,
            },
        )
        _expect_status(pending_for_revocation, 201)
        revocation_payload = pending_for_revocation.json()
        revoked = http.delete(
            f"/commerce/businesses/{business_id}/invitations/{revocation_payload['invitation']['id']}",
            headers=owner_headers,
        )
        _expect_status(revoked, 200)
        assert revoked.json()["status"] == "revoked"
        rejected_acceptance = http.post(
            "/commerce/invitations/accept",
            headers=invitee_headers,
            json={"secret": revocation_payload["secret"]},
        )
        _expect_status(rejected_acceptance, 409)

        # A non-owner role maps SQLSTATE 42501 to HTTP 403.
        non_owner_archive = http.post(
            f"/commerce/businesses/{business_id}/archive", headers=invitee_headers
        )
        _expect_status(non_owner_archive, 403)

        archived = http.post(
            f"/commerce/businesses/{business_id}/archive", headers=owner_headers
        )
        _expect_status(archived, 200)
        assert archived.json()["archived_at"] is not None

        archived_customer_write = http.post(
            f"/commerce/businesses/{business_id}/customers/{customer_id}/activities",
            headers=owner_headers,
            json={
                "activity_type": "note",
                "direction": "internal",
                "subject": "Should fail",
                "content": "Archived business is read-only",
            },
        )
        _expect_status(archived_customer_write, 409)

        # SQLSTATE 55000 (archived business) maps to HTTP 409; P0002 maps to 404.
        archived_invite = http.post(
            f"/commerce/businesses/{business_id}/invitations",
            headers=owner_headers,
            json={
                "contact_type": "email",
                "contact": f"oria-c1-archived-{uuid4().hex}@example.invalid",
                "role": "reader",
                "expires_in_seconds": 3600,
            },
        )
        _expect_status(archived_invite, 409)
        missing_context = http.get(
            f"/commerce/businesses/{uuid4()}", headers=owner_headers
        )
        _expect_status(missing_context, 404)
