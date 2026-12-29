"""Offline regression tests for ORIA Commerce C3 ticketing API and service."""
from __future__ import annotations

import hashlib
import json
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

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

from app.services.oria_commerce_service import CommerceError  # noqa: E402
from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService  # noqa: E402
from app.route import oria_commerce_ticketing as routes  # noqa: E402


USER_ID = "12121212-1212-4212-8212-121212121212"
BUSINESS_ID = "11111111-1111-4111-8111-111111111111"
EVENT_ID = "33333333-3333-4333-8333-333333333333"
ASSISTANT_ID = "66666666-6666-4666-8666-666666666666"
CONVERSATION_ID = "77777777-7777-4777-8777-777777777777"
TYPE_ID = "44444444-4444-4444-8444-444444444444"
ORDER_ID = "55555555-5555-4555-8555-555555555555"


class FakeRpc:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        result = self.client.responses.get(self.name, {})
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(data=result)


class FakeSupabaseClient:
    def __init__(self):
        self.calls = []
        self.responses = {}

    def rpc(self, name, params):
        return FakeRpc(self, name, params)


class TicketingServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeSupabaseClient()
        self.service = OriaCommerceTicketingService(self.client)

    def test_public_catalogue_calls_marketplace_only_rpc(self):
        self.client.responses["oria_commerce_ticketing_marketplace_public_events_list_v1"] = [
            {"id": EVENT_ID, "slug": "after-school-party-a1b2c3d4", "title": "Marketplace event"},
        ]
        result = self.service.list_public_events(100)
        self.assertEqual(
            self.client.calls[-1],
            ("oria_commerce_ticketing_marketplace_public_events_list_v1", {"p_limit": 100}),
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["slug"], "after-school-party-a1b2c3d4")

    def test_public_past_catalogue_calls_archive_rpc(self):
        self.client.responses["oria_commerce_ticketing_marketplace_past_events_list_v1"] = [
            {"id": EVENT_ID, "slug": "old-event-a1b2c3d4", "title": "Past marketplace event"},
        ]
        result = self.service.list_past_public_events(100)
        self.assertEqual(
            self.client.calls[-1],
            ("oria_commerce_ticketing_marketplace_past_events_list_v1", {"p_limit": 100}),
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["slug"], "old-event-a1b2c3d4")

    def test_public_event_detail_calls_marketplace_scoped_rpc(self):
        self.client.responses["oria_commerce_ticketing_marketplace_public_event_get_v1"] = {
            "id": EVENT_ID, "slug": "after-school-party-a1b2c3d4",
            "title": "Marketplace event", "ticket_types": [],
        }
        result = self.service.get_public_event("after-school-party-a1b2c3d4")
        self.assertEqual(
            self.client.calls[0],
            ("oria_commerce_ticketing_marketplace_public_event_get_v1", {"p_slug": "after-school-party-a1b2c3d4"}),
        )
        self.assertEqual(result["title"], "Marketplace event")

    def test_public_view_tracking_hashes_visitor_token_before_database_write(self):
        visitor_token = "visitor-token-for-a-single-browser-session"
        self.client.responses["oria_commerce_ticketing_public_track_view_v1"] = {"tracked": True}
        result = self.service.track_public_event_view("after-school-party-a1b2c3d4", visitor_token)
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticketing_public_track_view_v1")
        self.assertEqual(params["p_slug"], "after-school-party-a1b2c3d4")
        self.assertEqual(params["p_visitor_token_sha256"], hashlib.sha256(visitor_token.encode()).hexdigest())
        self.assertNotEqual(params["p_visitor_token_sha256"], visitor_token)
        self.assertTrue(result["tracked"])

        with self.assertRaises(CommerceError):
            self.service.track_public_event_view("../invalid", visitor_token)
        with self.assertRaises(CommerceError):
            self.service.track_public_event_view("after-school-party-a1b2c3d4", "short")

    def test_marketplace_commercial_summary_uses_tenant_scoped_rpc(self):
        self.client.responses["oria_commerce_ticketing_marketplace_business_summary_v1"] = {
            "business_id": BUSINESS_ID, "currency": "XAF",
            "period": {"start": "2026-12-01", "end": "2026-12-31"},
            "sales": {"gross_sales_total": 7000, "platform_commission_total": 500},
        }
        result = self.service.get_marketplace_commercial_summary(USER_ID, BUSINESS_ID, "2026-12-01", "2026-12-31")
        self.assertEqual(result["sales"]["platform_commission_total"], 500)
        self.assertEqual(self.client.calls[-1], (
            "oria_commerce_ticketing_marketplace_business_summary_v1",
            {"p_user_id": USER_ID, "p_business_id": BUSINESS_ID,
             "p_start_date": "2026-12-01", "p_end_date": "2026-12-31"},
        ))
        with self.assertRaises(CommerceError):
            self.service.get_marketplace_commercial_summary(USER_ID, BUSINESS_ID, "2026-12-31", "2026-12-01")

    @patch.dict("os.environ", {"TICKETING_PAYMENT_ADAPTER": "marzpay"})
    def test_public_payment_capabilities_marzpay_only_offers_airtel(self):
        self.assertEqual(self.service.get_public_payment_capabilities(), {
            "provider": "marzpay", "payment_mode": "ussd_push",
            "payment_methods": ["airtel_money"], "requires_event_destination": False,
            "payout_operators": ["airtel_money"],
        })

    def test_event_analytics_uses_owner_scoped_rpc(self):
        self.client.responses["oria_commerce_ticketing_event_analytics_get_v1"] = {
            "event_id": EVENT_ID, "views": 50, "paid_tickets": 12,
        }
        result = self.service.get_event_analytics(USER_ID, EVENT_ID)
        self.assertEqual(
            self.client.calls[-1],
            ("oria_commerce_ticketing_event_analytics_get_v1", {
                "p_user_id": USER_ID, "p_event_id": EVENT_ID,
            }),
        )
        self.assertEqual(result["views"], 50)

    def test_ticketing_admin_overview_calls_backend_only_rpc(self):
        self.client.responses["oria_commerce_ticketing_admin_overview_v1"] = {
            "gross_sales_total": 7000, "platform_commission_total": 500,
        }
        result = self.service.get_ticketing_admin_overview()
        self.assertEqual(self.client.calls[-1], ("oria_commerce_ticketing_admin_overview_v1", {}))
        self.assertEqual(result["gross_sales_total"], 7000)

    def test_admin_payout_update_validates_completion_reference_and_ambiguous_note(self):
        self.client.responses["oria_commerce_ticketing_payout_admin_update_v1"] = {
            "id": ORDER_ID, "status": "completed",
        }
        result = self.service.update_ticketing_payout_admin(
            ORDER_ID, "completed", "PAYOUT-REF-123",
        )
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticketing_payout_admin_update_v1")
        self.assertEqual(params["p_status"], "completed")
        self.assertEqual(params["p_provider_reference"], "PAYOUT-REF-123")
        self.assertIsNone(params["p_admin_note"])
        self.assertEqual(result["status"], "completed")

        for status in ("ambiguous", "failed"):
            with self.assertRaises(CommerceError):
                self.service.update_ticketing_payout_admin(ORDER_ID, status)
        with self.assertRaises(CommerceError):
            self.service.update_ticketing_payout_admin(ORDER_ID, "completed")
        with self.assertRaises(CommerceError):
            self.service.update_ticketing_payout_admin(ORDER_ID, "unknown")

    def test_ticketing_wallet_uses_owner_scoped_rpc(self):
        self.client.responses["oria_commerce_ticketing_wallet_get_v1"] = {
            "business_id": BUSINESS_ID, "available_balance": 2750,
        }
        result = self.service.get_ticketing_wallet(USER_ID, BUSINESS_ID)
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticketing_wallet_get_v1")
        self.assertEqual(params, {"p_user_id": USER_ID, "p_business_id": BUSINESS_ID})
        self.assertEqual(result["available_balance"], 2750)

    def test_payout_request_validates_mobile_number_and_uses_atomic_rpc(self):
        self.client.responses["oria_commerce_ticketing_payout_request_create_v1"] = {
            "request": {"id": ORDER_ID, "status": "pending_review"},
            "available_balance": 1750,
        }
        result = self.service.create_ticketing_payout_request(
            USER_ID, BUSINESS_ID, 1000, "airtel_money", "+24106000000",
        )
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticketing_payout_request_create_v1")
        self.assertEqual(params["p_amount"], 1000)
        self.assertEqual(params["p_payout_operator"], "airtel_money")
        self.assertEqual(params["p_payout_phone"], "+24106000000")
        self.assertEqual(result["available_balance"], 1750)

        with self.assertRaises(CommerceError):
            self.service.create_ticketing_payout_request(
                USER_ID, BUSINESS_ID, 1000, "airtel_money", "060000000",
            )
        with self.assertRaises(CommerceError):
            self.service.create_ticketing_payout_request(
                USER_ID, BUSINESS_ID, 0, "airtel_money", "+24106000000",
            )

    def test_payout_cancellation_uses_request_scoped_rpc(self):
        self.client.responses["oria_commerce_ticketing_payout_cancel_v1"] = {
            "id": ORDER_ID, "status": "cancelled",
        }
        result = self.service.cancel_ticketing_payout_request(USER_ID, ORDER_ID)
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticketing_payout_cancel_v1")
        self.assertEqual(params, {"p_user_id": USER_ID, "p_payout_request_id": ORDER_ID})
        self.assertEqual(result["status"], "cancelled")

    def test_create_event_generates_slug_and_uses_business_scoped_rpc(self):
        self.client.responses["oria_commerce_event_create_v1"] = {
            "id": EVENT_ID, "business_id": BUSINESS_ID, "title": "After School Party",
        }
        result = self.service.create_event(USER_ID, BUSINESS_ID, {
            "title": "After School Party",
            "venue": "Libreville",
            "starts_at": "2026-12-20T19:00:00+01:00",
        })
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_event_create_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_business_id"], BUSINESS_ID)
        self.assertTrue(params["p_slug"].startswith("after-school-party-"))
        self.assertEqual(result["id"], EVENT_ID)

    def test_standalone_marketplace_event_uses_atomic_creation_rpc(self):
        self.client.responses["oria_commerce_ticketing_marketplace_event_create_v1"] = {
            "id": EVENT_ID, "title": "Marketplace event", "marketplace_enabled": True,
        }
        result = self.service.create_event(USER_ID, BUSINESS_ID, {
            "title": "Marketplace event",
            "venue": "Libreville",
            "starts_at": "2026-12-20T19:00:00+01:00",
            "marketplace_mode": True,
        })
        self.assertEqual(result["id"], EVENT_ID)
        self.assertEqual(len(self.client.calls), 1)
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_ticketing_marketplace_event_create_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_business_id"], BUSINESS_ID)
        self.assertEqual(params["p_title"], "Marketplace event")

    def test_update_event_calls_business_scoped_update_rpc(self):
        self.client.responses["oria_commerce_event_update_v1"] = {"id": EVENT_ID, "title": "New date"}
        self.service.update_event(USER_ID, EVENT_ID, {
            "title": "New date", "venue": "Libreville",
            "starts_at": "2026-12-21T20:00:00+01:00",
        })
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_event_update_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_event_id"], EVENT_ID)
        self.assertEqual(params["p_title"], "New date")

    def test_update_ticket_type_uses_scoped_rpc_and_preserves_active_flag(self):
        self.client.responses["oria_commerce_ticket_type_update_v1"] = {
            "id": TYPE_ID, "unit_price": 5500, "is_active": True,
        }
        result = self.service.update_ticket_type(USER_ID, EVENT_ID, TYPE_ID, {
            "name": "Standard", "description": "New tarif", "unit_price": 5500,
            "quantity_total": 120, "is_active": True,
        })
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_ticket_type_update_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_event_id"], EVENT_ID)
        self.assertEqual(params["p_ticket_type_id"], TYPE_ID)
        self.assertEqual(params["p_unit_price"], 5500)
        self.assertTrue(params["p_is_active"])
        self.assertEqual(result["unit_price"], 5500)

    def test_archive_event_uses_owner_scoped_rpc(self):
        self.client.responses["oria_commerce_event_archive_v1"] = {
            "id": EVENT_ID, "archived_at": "2026-12-07T10:00:00+01:00",
        }
        self.service.archive_event(USER_ID, EVENT_ID)
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_event_archive_v1")
        self.assertEqual(params["p_user_id"], USER_ID)
        self.assertEqual(params["p_event_id"], EVENT_ID)

    def test_public_order_captures_payer_identity_at_reservation_and_only_sends_token_hash(self):
        self.client.responses["oria_commerce_ticketing_marketplace_public_event_get_v1"] = {
            "id": EVENT_ID, "slug": "after-school-party-a1b2c3d4",
            "airtel_money_number": "+24107000123",
            "moov_money_number": "+24106000123",
            "payment_instructions": "Utilisez la référence de commande.",
        }
        self.client.responses["oria_commerce_public_order_create_v2"] = {
            "id": ORDER_ID, "reference": "EVT-ABC1234567", "payment_status": "pending_payment",
            "payer_name": "Aline Moussavou", "payer_phone": "+24106000999",
            "payment_method": "airtel_money", "airtel_money_number": "+24107000123",
            "payment_instructions": "Utilisez la référence de commande.",
        }
        result = self.service.create_public_order("after-school-party-a1b2c3d4", {
            "ticket_type_id": TYPE_ID,
            "quantity": 2,
            "buyer_name": "Jean-Marc Moussavou",
            "buyer_phone": "+24106000000",
            "buyer_email": "",
            "payer_name": " Aline Moussavou ",
            "payer_phone": " +24106000999 ",
            "payment_method": "airtel_money",
        })
        event_call = self.client.calls[0]
        self.assertEqual(event_call, ("oria_commerce_ticketing_marketplace_public_event_get_v1", {"p_slug": "after-school-party-a1b2c3d4"}))
        name, params = self.client.calls[1]
        self.assertEqual(name, "oria_commerce_public_order_create_v2")
        self.assertEqual(params["p_access_token_sha256"], hashlib.sha256(result["access_token"].encode()).hexdigest())
        self.assertEqual(params["p_payer_name"], "Aline Moussavou")
        self.assertEqual(params["p_payer_phone"], "+24106000999")
        self.assertNotIn("access_token", params)
        self.assertNotIn("access_token_sha256", result["order"])
        self.assertEqual(result["order"]["id"], ORDER_ID)
        self.assertEqual(result["payment"]["adapter"], "manual_mobile_money")
        self.assertEqual(result["payment"]["mode"], "manual_transfer")
        self.assertEqual(result["payment"]["recipient_number"], "+24107000123")
        self.assertFalse(result["payment"]["automatic_confirmation"])
        self.assertFalse(result["payment"]["issues_tickets"])

    def test_public_checkout_rejects_event_after_its_end_time(self):
        self.client.responses["oria_commerce_ticketing_marketplace_public_event_get_v1"] = {
            "id": EVENT_ID,
            "slug": "past-event-a1b2c3d4",
            "starts_at": "2025-01-01T18:00:00+00:00",
            "ends_at": "2025-01-01T23:00:00+00:00",
            "ticket_types": [{
                "id": TYPE_ID, "unit_price": 5000, "available": 10,
            }],
        }

        with self.assertRaises(CommerceError) as order_error:
            self.service.create_public_order("past-event-a1b2c3d4", {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean Mba",
                "buyer_phone": "+24106000000",
                "payer_name": "Jean Mba",
                "payer_phone": "+24106000000",
                "payment_method": "airtel_money",
            })
        self.assertEqual(order_error.exception.status_code, 410)
        self.assertEqual(len(self.client.calls), 1)

        with self.assertRaises(CommerceError) as quote_error:
            self.service.quote_public_checkout("past-event-a1b2c3d4", {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "payer_phone": "+24106000000",
                "payment_method": "airtel_money",
            })
        self.assertEqual(quote_error.exception.status_code, 410)
        self.assertEqual(len(self.client.calls), 2)

    def test_missing_manual_payment_destination_fails_before_order_reservation(self):
        self.client.responses["oria_commerce_ticketing_marketplace_public_event_get_v1"] = {
            "id": EVENT_ID, "slug": "after-school-party-a1b2c3d4",
            "airtel_money_number": None, "moov_money_number": None,
        }
        with self.assertRaises(CommerceError):
            self.service.create_public_order("after-school-party-a1b2c3d4", {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean Mba",
                "buyer_phone": "+24106000000",
                "payer_name": "Aline Mba",
                "payer_phone": "+24106000999",
                "payment_method": "airtel_money",
            })
        self.assertEqual(
            [name for name, _ in self.client.calls],
            ["oria_commerce_ticketing_marketplace_public_event_get_v1"],
        )

    @patch.dict("os.environ", {"TICKETING_PAYMENT_ADAPTER": "ebilling"})
    def test_unconfigured_ebilling_adapter_fails_before_order_reservation(self):
        with self.assertRaises(CommerceError):
            self.service.create_public_order("after-school-party-a1b2c3d4", {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean Mba",
                "buyer_phone": "+24106000000",
                "payer_name": "Aline Mba",
                "payer_phone": "+24106000999",
                "payment_method": "airtel_money",
            })
        self.assertEqual(self.client.calls, [])

    def test_public_payment_confirmation_uses_payer_details_saved_at_reservation(self):
        self.client.responses["oria_commerce_public_order_mark_payment_submitted_v3"] = {
            "id": ORDER_ID, "payment_status": "payment_submitted",
        }
        result = self.service.submit_public_payment("opaque-order-access-token")
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_public_order_mark_payment_submitted_v3")
        self.assertEqual(
            params["p_access_token_sha256"],
            hashlib.sha256("opaque-order-access-token".encode()).hexdigest(),
        )
        self.assertEqual(result["payment_status"], "payment_submitted")

    def test_assistant_checkout_reuses_c3_order_engine_with_conversation_idempotency(self):
        visitor_token = "visitor-secret-that-is-long-enough-for-assistant-ticketing"
        fields = {
            "ticket_type_id": TYPE_ID,
            "quantity": 2,
            "buyer_name": " Jean-Marc Moussavou ",
            "buyer_phone": "+24106000000",
            "buyer_email": "  ",
            "payment_method": "airtel_money",
        }
        self.client.responses["oria_commerce_assistant_ticket_order_create_v1"] = {
            "order": {"id": ORDER_ID, "payment_status": "pending_payment"},
            "replayed": False,
        }

        result = self.service.create_assistant_order(
            "after-school-assistant",
            ASSISTANT_ID,
            CONVERSATION_ID,
            visitor_token,
            "66666666-6666-4666-8666-666666666666",
            fields,
        )

        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_assistant_ticket_order_create_v1")
        self.assertEqual(params["p_assistant_id"], ASSISTANT_ID)
        self.assertEqual(params["p_conversation_id"], CONVERSATION_ID)
        self.assertEqual(params["p_visitor_token_sha256"], hashlib.sha256(visitor_token.encode()).hexdigest())
        self.assertEqual(params["p_buyer_name"], "Jean-Marc Moussavou")
        self.assertIsNone(params["p_buyer_email"])
        expected_payload = {
            "ticket_type_id": TYPE_ID,
            "quantity": 2,
            "buyer_name": "Jean-Marc Moussavou",
            "buyer_phone": "+24106000000",
            "buyer_email": None,
            "payment_method": "airtel_money",
        }
        expected_hash = hashlib.sha256(
            json.dumps(expected_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self.assertEqual(params["p_payload_sha256"], expected_hash)
        self.assertEqual(result["order"]["id"], ORDER_ID)
        self.assertNotIn("access_token", result)
        self.assertIn("p_access_token_sha256", params)

    def test_assistant_ticket_order_methods_use_visitor_scoped_rpc(self):
        visitor_token = "visitor-secret-that-is-long-enough-for-assistant-ticketing"
        self.client.responses["oria_commerce_assistant_ticket_orders_list_v1"] = [
            {"order_id": ORDER_ID, "payment_status": "pending_payment"}
        ]
        orders = self.service.list_assistant_orders(ASSISTANT_ID, CONVERSATION_ID, visitor_token)
        self.assertEqual(orders[0]["order_id"], ORDER_ID)
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_assistant_ticket_orders_list_v1")
        self.assertEqual(params["p_visitor_token_sha256"], hashlib.sha256(visitor_token.encode()).hexdigest())

        self.client.responses["oria_commerce_assistant_ticket_payment_submit_v2"] = {
            "order_id": ORDER_ID, "order": {"payment_status": "payment_submitted"}
        }
        payment = self.service.submit_assistant_order_payment(
            ASSISTANT_ID, CONVERSATION_ID, visitor_token, ORDER_ID,
            "Aline Moussavou", "+24106000999",
        )
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_assistant_ticket_payment_submit_v2")
        self.assertEqual(params["p_payer_name"], "Aline Moussavou")
        self.assertEqual(params["p_payer_phone"], "+24106000999")
        self.assertNotIn("p_payment_reference", params)
        self.assertEqual(payment["order"]["payment_status"], "payment_submitted")

    def test_assistant_public_event_discovery_rejects_malformed_slug(self):
        with self.assertRaises(CommerceError):
            self.service.list_public_events_for_assistant("../private")
        self.assertEqual(self.client.calls, [])

    def test_only_airtel_and_moov_are_allowed_for_public_checkout(self):
        with self.assertRaises(CommerceError):
            self.service.create_public_order("event-abc", {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean",
                "buyer_phone": "+24106000000",
                "payment_method": "cash",
            })
        self.assertEqual(self.client.calls, [])

    def test_manual_mobile_money_sale_requires_payer_and_issues_secure_customer_access(self):
        base = {
            "ticket_type_id": TYPE_ID,
            "quantity": 1,
            "buyer_name": "Jean",
            "buyer_phone": "+24106000000",
            "payment_method": "airtel_money",
        }
        with self.assertRaises(CommerceError):
            self.service.create_manual_order(USER_ID, EVENT_ID, base)
        self.assertEqual(self.client.calls, [])

        self.client.responses["oria_commerce_order_create_manual_v3"] = {
            "id": ORDER_ID,
            "payment_status": "payment_submitted",
            "payer_name": "Aline Moussavou",
            "payer_phone": "+24106000999",
            "event_slug": "after-school-party-a1b2c3d4",
        }
        order = self.service.create_manual_order(USER_ID, EVENT_ID, {
            **base,
            "buyer_email": " JEAN@example.com ",
            "payer_name": " Aline Moussavou ",
            "payer_phone": " +24106000999 ",
        })
        name, params = self.client.calls[-1]
        self.assertEqual(name, "oria_commerce_order_create_manual_v3")
        self.assertEqual(params["p_payer_name"], "Aline Moussavou")
        self.assertEqual(params["p_payer_phone"], "+24106000999")
        self.assertEqual(params["p_buyer_email"], "jean@example.com")
        self.assertEqual(len(params["p_access_token_sha256"]), 64)
        self.assertNotIn("access_token_sha256", order)
        self.assertEqual(order["payment_status"], "payment_submitted")
        self.assertIn("/e/after-school-party-a1b2c3d4?order=", order["ticket_access_url"])
        raw_token = order["ticket_access_url"].split("?order=", 1)[1]
        self.assertEqual(
            params["p_access_token_sha256"],
            hashlib.sha256(raw_token.encode()).hexdigest(),
        )

    def test_manual_ticket_email_is_validated_before_rpc(self):
        with self.assertRaises(CommerceError):
            self.service.create_manual_order(USER_ID, EVENT_ID, {
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean",
                "buyer_phone": "+24106000000",
                "buyer_email": "adresse-invalide",
                "payment_method": "cash",
            })
        self.assertEqual(self.client.calls, [])

    def test_payment_validation_is_scoped_to_event_and_order(self):
        self.client.responses["oria_commerce_order_validate_payment_v1"] = {
            "id": ORDER_ID, "event_id": EVENT_ID, "payment_status": "paid",
        }
        self.service.validate_payment(
            USER_ID, EVENT_ID, ORDER_ID,
            payment_reference="AIR-REF-123456",
            note="Vérifié",
        )
        name, params = self.client.calls[0]
        self.assertEqual(name, "oria_commerce_order_validate_payment_v1")
        self.assertEqual(params["p_event_id"], EVENT_ID)
        self.assertEqual(params["p_order_id"], ORDER_ID)
        self.assertEqual(params["p_payment_reference"], "AIR-REF-123456")
        self.assertEqual(params["p_payment_note"], "Vérifié")

    def test_checkin_rejects_malformed_qr_before_rpc(self):
        with self.assertRaises(CommerceError):
            self.service.checkin(USER_ID, EVENT_ID, "not-a-uuid")
        self.assertEqual(self.client.calls, [])

    def test_whatsapp_confirmation_link_is_prefilled_not_sent(self):
        url = self.service.whatsapp_confirmation_url(
            "+24106000000", "After School Party", "EVT-ABC123", 7000, "XAF"
        )
        self.assertTrue(url.startswith("https://wa.me/24106000000?text="))
        self.assertNotIn("messages", url)


class FakeAuth:
    def get_user(self, token: str):
        if token != "valid-access-token":
            raise RuntimeError("invalid token")
        return SimpleNamespace(user=SimpleNamespace(id=USER_ID))


class FakeSupabase:
    auth = FakeAuth()


class FakeTicketDeliveryService:
    def __init__(self):
        self.calls = []

    def send_paid_order_email(self, user_id, event_id, order_id):
        self.calls.append((user_id, event_id, order_id))
        return {"status": "sent", "recipient": "jean@example.test"}


class FakeOperationsService:
    def get_public_document_pdf(self, access_token):
        return b"%PDF-receipt", "REC-C15-000001"


class FakeTicketingService:
    def __init__(self):
        self.calls = []

    def create_manual_order(self, user_id, event_id, fields):
        self.calls.append(("create_manual_order", user_id, event_id, fields))
        return {
            "id": ORDER_ID,
            "payment_status": "paid",
            "ticket_access_url": "/e/after-school-party-a1b2c3d4?order=" + ("x" * 43),
        }

    def create_event(self, user_id, business_id, fields):
        self.calls.append(("create_event", user_id, business_id, fields))
        return {"id": EVENT_ID, "business_id": business_id, "slug": "after-school-party-a1b2c3d4"}

    def update_event(self, user_id, event_id, fields):
        self.calls.append(("update_event", user_id, event_id, fields))
        return {"id": event_id, **fields, "status": "published"}

    def update_ticket_type(self, user_id, event_id, ticket_type_id, fields):
        self.calls.append(("update_ticket_type", user_id, event_id, ticket_type_id, fields))
        return {"id": ticket_type_id, **fields}

    def archive_event(self, user_id, event_id):
        self.calls.append(("archive_event", user_id, event_id))
        return {"id": event_id, "archived_at": "2026-12-07T10:00:00+01:00"}

    def track_public_event_view(self, slug, visitor_token):
        self.calls.append(("track_public_event_view", slug, visitor_token))
        return {"tracked": True}

    def get_public_payment_capabilities(self):
        self.calls.append(("get_public_payment_capabilities",))
        return {
            "provider": "marzpay", "payment_mode": "ussd_push",
            "payment_methods": ["airtel_money"],
            "requires_event_destination": False,
            "payout_operators": ["airtel_money"],
        }

    def get_marketplace_commercial_summary(self, user_id, business_id, start_date, end_date):
        self.calls.append(("get_marketplace_commercial_summary", user_id, business_id, start_date, end_date))
        return {
            "business_id": business_id, "currency": "XAF",
            "period": {"start": start_date, "end": end_date},
            "sales": {"gross_sales_total": 7000, "platform_commission_total": 500},
            "daily": [], "by_event": [],
        }

    def get_event_analytics(self, user_id, event_id):
        self.calls.append(("get_event_analytics", user_id, event_id))
        return {
            "event_id": event_id, "views": 50, "checkout_starts": 10,
            "paid_orders": 8, "paid_tickets": 12, "checked_in_tickets": 5,
            "checkout_conversion_rate": 20.0, "purchase_conversion_rate": 16.0,
            "checkin_rate": 41.67,
        }

    def list_past_public_events(self, limit=48):
        self.calls.append(("list_past_public_events", limit))
        return [{
            "id": EVENT_ID, "slug": "old-event-a1b2c3d4",
            "title": "Past event", "venue": "Libreville",
        }]

    def get_public_event(self, slug):
        self.calls.append(("get_public_event", slug))
        return {"slug": slug, "title": "After School Party", "ticket_types": []}

    def create_public_order(self, slug, fields):
        self.calls.append(("create_public_order", slug, fields))
        return {
            "order": {
                "id": ORDER_ID, "payment_status": "pending_payment",
                "payer_name": fields["payer_name"], "payer_phone": fields["payer_phone"],
            },
            "access_token": "x" * 43,
        }

    def get_public_order(self, access_token):
        self.calls.append(("get_public_order", access_token))
        return {
            "order": {"payment_status": "paid", "reference": "EVT-TEST", "buyer_name": "Jean Mba"},
            "event": {"title": "OUT OF LINE", "venue": "Libreville"},
            "ticket_type": {"name": "Standard"},
            "tickets": [{"ticket_code": "TKT-TEST", "qr_token": "00000000-0000-4000-8000-000000000001", "holder_name": "Jean Mba"}],
        }

    def get_ticketing_admin_overview(self):
        self.calls.append(("get_ticketing_admin_overview",))
        return {
            "gross_sales_total": 7000,
            "platform_commission_total": 500,
            "organizers": [],
            "payout_requests": [],
        }

    def update_ticketing_payout_admin(self, payout_request_id, status, reference, note):
        if status == "completed" and not str(reference or "").strip():
            raise CommerceError(422, "A provider reference is required to complete a payout.")
        if status in {"ambiguous", "failed"} and not str(note or "").strip():
            raise CommerceError(422, "An explanation is required for this payout status.")
        self.calls.append(("update_ticketing_payout_admin", payout_request_id, status, reference, note))
        return {"id": payout_request_id, "status": status}

    def get_ticketing_wallet(self, user_id, business_id):
        self.calls.append(("get_ticketing_wallet", user_id, business_id))
        return {"business_id": business_id, "available_balance": 2750, "currency": "XAF"}

    def create_ticketing_payout_request(
        self, user_id, business_id, amount, operator, phone,
        expected_provider_fee_amount=None, expected_total_debit_amount=None,
    ):
        self.calls.append((
            "create_ticketing_payout_request", user_id, business_id, amount, operator, phone,
            expected_provider_fee_amount, expected_total_debit_amount,
        ))
        return {"request": {"id": ORDER_ID, "status": "pending_review"}, "available_balance": 1750}

    def cancel_ticketing_payout_request(self, user_id, payout_request_id):
        self.calls.append(("cancel_ticketing_payout_request", user_id, payout_request_id))
        return {"id": payout_request_id, "status": "cancelled"}

    def checkin(self, user_id, event_id, qr_token):
        self.calls.append(("checkin", user_id, event_id, qr_token))
        return {"result": "accepted"}


class TicketingRouteTests(unittest.TestCase):
    def setUp(self):
        routes.supabase = FakeSupabase()
        self.service = FakeTicketingService()
        self.delivery = FakeTicketDeliveryService()
        routes.ticketing_service = self.service
        routes.ticket_delivery_service = self.delivery
        routes.operations_service = FakeOperationsService()
        app = FastAPI()
        app.include_router(routes.router)
        app.include_router(routes.public_router)
        self.http = TestClient(app)
        self.auth = {"Authorization": "Bearer valid-access-token"}

    def tearDown(self):
        self.http.close()

    def test_marketplace_commercial_summary_requires_authenticated_organizer(self):
        path = f"/commerce/businesses/{BUSINESS_ID}/ticketing/commercial-summary?start_date=2026-12-01&end_date=2026-12-31"
        self.assertEqual(self.http.get(path).status_code, 401)
        response = self.http.get(path, headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["summary"]["sales"]["platform_commission_total"], 500)
        self.assertEqual(self.service.calls[-1], (
            "get_marketplace_commercial_summary", USER_ID, BUSINESS_ID, "2026-12-01", "2026-12-31"
        ))

    def test_public_payment_capabilities_only_exposes_airtel(self):
        response = self.http.get("/public/commerce/payment-capabilities")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["capabilities"]["payment_methods"], ["airtel_money"])
        self.assertFalse(response.json()["capabilities"]["requires_event_destination"])

    def test_public_view_tracking_and_authenticated_event_analytics_routes(self):
        visitor_token = "visitor-token-from-local-storage-123456"
        tracked = self.http.post(
            "/public/commerce/events/after-school-party-a1b2c3d4/track-view",
            json={"visitor_token": visitor_token},
        )
        self.assertEqual(tracked.status_code, 200)
        self.assertTrue(tracked.json()["tracked"])
        self.assertEqual(
            self.service.calls[-1],
            ("track_public_event_view", "after-school-party-a1b2c3d4", visitor_token),
        )

        invalid = self.http.post(
            "/public/commerce/events/after-school-party-a1b2c3d4/track-view",
            json={"visitor_token": "short"},
        )
        self.assertEqual(invalid.status_code, 422)

        denied = self.http.get(f"/commerce/events/{EVENT_ID}/analytics")
        self.assertEqual(denied.status_code, 401)

        allowed = self.http.get(f"/commerce/events/{EVENT_ID}/analytics", headers=self.auth)
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["analytics"]["views"], 50)
        self.assertEqual(self.service.calls[-1], ("get_event_analytics", USER_ID, EVENT_ID))

    def test_platform_admin_finance_routes_fail_closed_and_require_allowlisted_user(self):
        import os
        from unittest.mock import patch

        path = "/commerce/marketplace/admin/finance"
        with patch.dict(os.environ, {"TICKETING_PLATFORM_ADMIN_USER_IDS": ""}):
            denied = self.http.get(path, headers=self.auth)
        self.assertEqual(denied.status_code, 403)

        with patch.dict(os.environ, {"TICKETING_PLATFORM_ADMIN_USER_IDS": "99999999-9999-4999-8999-999999999999"}):
            denied = self.http.get(path, headers=self.auth)
        self.assertEqual(denied.status_code, 403)

        with patch.dict(os.environ, {"TICKETING_PLATFORM_ADMIN_USER_IDS": USER_ID}):
            allowed = self.http.get(path, headers=self.auth)
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.json()["overview"]["gross_sales_total"], 7000)
            self.assertEqual(self.service.calls[-1], ("get_ticketing_admin_overview",))

            missing_reference = self.http.post(
                f"/commerce/marketplace/admin/payout-requests/{ORDER_ID}/status",
                headers=self.auth,
                json={"status": "completed"},
            )
            self.assertEqual(missing_reference.status_code, 422)

            completed = self.http.post(
                f"/commerce/marketplace/admin/payout-requests/{ORDER_ID}/status",
                headers=self.auth,
                json={"status": "completed", "provider_reference": "PAY-REF-001"},
            )
            self.assertEqual(completed.status_code, 200)
            self.assertEqual(completed.json()["payout_request"]["status"], "completed")
            self.assertEqual(
                self.service.calls[-1],
                ("update_ticketing_payout_admin", ORDER_ID, "completed", "PAY-REF-001", None),
            )

    def test_organizer_wallet_and_payout_routes_require_authentication(self):
        unauthenticated = self.http.get(f"/commerce/businesses/{BUSINESS_ID}/wallet")
        self.assertEqual(unauthenticated.status_code, 401)

        wallet = self.http.get(
            f"/commerce/businesses/{BUSINESS_ID}/wallet", headers=self.auth,
        )
        self.assertEqual(wallet.status_code, 200)
        self.assertEqual(wallet.json()["wallet"]["available_balance"], 2750)
        self.assertEqual(self.service.calls[-1], ("get_ticketing_wallet", USER_ID, BUSINESS_ID))

        invalid = self.http.post(
            f"/commerce/businesses/{BUSINESS_ID}/payout-requests",
            headers=self.auth,
            json={"amount": 1000, "payout_operator": "airtel_money", "payout_phone": "060000000"},
        )
        self.assertEqual(invalid.status_code, 422)

        created = self.http.post(
            f"/commerce/businesses/{BUSINESS_ID}/payout-requests",
            headers=self.auth,
            json={"amount": 1000, "payout_operator": "airtel_money", "payout_phone": "+24106000000"},
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["payout_request"]["request"]["status"], "pending_review")
        self.assertEqual(self.service.calls[-1][0], "create_ticketing_payout_request")

        cancelled = self.http.post(
            f"/commerce/payout-requests/{ORDER_ID}/cancel", headers=self.auth,
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["payout_request"]["status"], "cancelled")
        self.assertEqual(self.service.calls[-1], ("cancel_ticketing_payout_request", USER_ID, ORDER_ID))

    def test_private_event_creation_requires_bearer_and_timezone(self):
        base = f"/commerce/businesses/{BUSINESS_ID}/events"
        unauthorized = self.http.post(base, json={"title": "After School Party", "venue": "Libreville", "starts_at": "2026-12-20T19:00:00+01:00"})
        self.assertEqual(unauthorized.status_code, 401)
        naive = self.http.post(
            base, headers=self.auth,
            json={"title": "After School Party", "venue": "Libreville", "starts_at": "2026-12-20T19:00:00"},
        )
        self.assertEqual(naive.status_code, 422)
        valid = self.http.post(
            base, headers=self.auth,
            json={"title": "After School Party", "venue": "Libreville", "starts_at": "2026-12-20T19:00:00+01:00"},
        )
        self.assertEqual(valid.status_code, 201)
        self.assertEqual(valid.json()["public_url_path"], "/e/after-school-party-a1b2c3d4")
        self.assertEqual(self.service.calls[-1][1], USER_ID)

    def test_standalone_event_creation_passes_marketplace_scope(self):
        response = self.http.post(
            f"/commerce/businesses/{BUSINESS_ID}/events",
            headers=self.auth,
            json={
                "title": "Marketplace event",
                "venue": "Libreville",
                "starts_at": "2026-12-20T19:00:00+01:00",
                "marketplace_mode": True,
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.service.calls[-1][0], "create_event")
        self.assertTrue(self.service.calls[-1][3]["marketplace_mode"])

    def test_published_event_can_be_edited_with_authenticated_owner(self):
        response = self.http.patch(
            f"/commerce/events/{EVENT_ID}",
            headers=self.auth,
            json={
                "title": "After School — nouvelle date",
                "description": "Mise à jour",
                "venue": "Libreville",
                "starts_at": "2026-12-21T20:00:00+01:00",
                "ends_at": None,
                "sales_open_at": None,
                "sales_close_at": None,
                "airtel_money_number": "+24107000000",
                "moov_money_number": "+24106000000",
                "payment_instructions": "Nouvelles consignes",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.service.calls[-1][0], "update_event")
        self.assertEqual(self.service.calls[-1][1], USER_ID)

    def test_ticket_type_update_and_event_archive_require_authenticated_owner(self):
        body = {
            "name": "Standard", "description": "Tarif modifié",
            "unit_price": 5500, "quantity_total": 120, "is_active": True,
        }
        updated = self.http.patch(
            f"/commerce/events/{EVENT_ID}/ticket-types/{TYPE_ID}",
            headers=self.auth, json=body,
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.service.calls[-1][0], "update_ticket_type")
        self.assertEqual(self.service.calls[-1][3], TYPE_ID)

        archived = self.http.delete(f"/commerce/events/{EVENT_ID}", headers=self.auth)
        self.assertEqual(archived.status_code, 200)
        self.assertEqual(archived.json()["success"], True)
        self.assertEqual(self.service.calls[-1][0], "archive_event")

    def test_public_past_events_route_returns_archive_catalogue(self):
        response = self.http.get("/public/commerce/events/past?limit=24")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["events"][0]["slug"], "old-event-a1b2c3d4")
        self.assertEqual(self.service.calls[-1], ("list_past_public_events", 24))

    def test_public_event_and_order_checkout_do_not_require_oria_session(self):
        event = self.http.get("/public/commerce/events/after-school-party-a1b2c3d4")
        self.assertEqual(event.status_code, 200)
        order = self.http.post(
            "/public/commerce/events/after-school-party-a1b2c3d4/orders",
            json={
                "ticket_type_id": TYPE_ID,
                "quantity": 2,
                "buyer_name": "Jean-Marc Moussavou",
                "buyer_phone": "+24106000000",
                "payer_name": "Aline Moussavou",
                "payer_phone": "+24106000999",
                "payment_method": "moov_money",
            },
        )
        self.assertEqual(order.status_code, 201)
        self.assertEqual(order.json()["order"]["payment_status"], "pending_payment")
        self.assertEqual(order.json()["order"]["payer_name"], "Aline Moussavou")
        self.assertEqual(order.json()["order"]["payer_phone"], "+24106000999")
        self.assertEqual(len(order.json()["access_token"]), 43)

    def test_manual_ticket_sale_returns_secure_customer_link_and_uses_email_not_whatsapp(self):
        response = self.http.post(
            f"/commerce/events/{EVENT_ID}/orders/manual",
            headers=self.auth,
            json={
                "ticket_type_id": TYPE_ID,
                "quantity": 1,
                "buyer_name": "Jean Mba",
                "buyer_phone": "+24106000000",
                "buyer_email": "jean@example.test",
                "payment_method": "cash",
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertIn("/e/after-school-party-a1b2c3d4?order=", response.json()["ticket_access_url"])
        self.assertEqual(response.json()["email_delivery"]["status"], "sent")
        self.assertEqual(len(self.delivery.calls), 1)
        self.assertEqual(self.delivery.calls[0][2], ORDER_ID)
        self.assertNotIn("whatsapp_url", response.json())

    def test_public_receipt_download_uses_the_ticket_access_token(self):
        token = "x" * 43
        response = self.http.get(f"/public/commerce/orders/{token}/receipt.pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertEqual(response.content, b"%PDF-receipt")
        self.assertIn("REC-C15-000001.pdf", response.headers["content-disposition"])

    @patch("app.services.oria_commerce_ticket_pdf.build_ticket_pdf", return_value=(b"%PDF-ticket", "tickets.pdf"))
    def test_public_ticket_pdf_download_returns_complete_attachment(self, build_pdf):
        token = "x" * 43
        response = self.http.get(f"/public/commerce/orders/{token}/tickets.pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertEqual(response.headers["content-length"], str(len(b"%PDF-ticket")))
        self.assertIn('attachment; filename="tickets.pdf"', response.headers["content-disposition"])
        self.assertEqual(response.content, b"%PDF-ticket")
        self.assertEqual(self.service.calls[-1], ("get_public_order", token))
        build_pdf.assert_called_once()

    def test_checkin_requires_authenticated_organizer(self):
        path = f"/commerce/events/{EVENT_ID}/check-in"
        response = self.http.post(path, headers=self.auth, json={"qr_token": str(uuid4())})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"], "accepted")
        self.assertEqual(self.service.calls[-1][1], USER_ID)


if __name__ == "__main__":
    unittest.main()
