from __future__ import annotations

import unittest
from datetime import date
from zoneinfo import ZoneInfo

from app.services.oria_commerce_activity_analytics_service import (
    OriaCommerceActivityAnalyticsService,
    _aggregate,
    _compare_summaries,
)
from app.services.oria_commerce_service import CommerceError


class FakeCommerceContext:
    def get_context(self, user_id: str, business_id: str):
        return {
            "business": {
                "id": business_id,
                "owner_user_id": user_id,
                "currency": "XAF",
                "timezone": "Africa/Libreville",
                "business_type": "commerce",
            },
            "member": {"role": "owner", "status": "active"},
        }


class ActivityAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2026, 11, 1)
        self.end = date(2026, 11, 30)
        self.tz = ZoneInfo("Africa/Libreville")
        self.business = {
            "currency": "XAF",
            "timezone": "Africa/Libreville",
            "business_type": "commerce",
        }

    def test_aggregates_operations_payments_refunds_and_currencies_separately(self):
        data = {
            "customers": [
                {"id": "c1", "status": "lead", "created_at": "2026-11-02T10:00:00+01:00"},
                {"id": "c2", "status": "customer", "created_at": "2026-10-02T10:00:00+01:00"},
                {"id": "c3", "status": "inactive", "created_at": "2026-09-02T10:00:00+01:00"},
            ],
            "activities": [
                {"activity_type": "call", "occurred_at": "2026-11-04T10:00:00+01:00"},
                {"activity_type": "note", "occurred_at": "2026-11-05T10:00:00+01:00"},
            ],
            "operations": [
                {
                    "id": "op-xaf", "customer_id": "c1", "operation_type": "sale",
                    "status": "confirmed", "total_amount": 1000, "currency": "XAF",
                    "occurred_at": "2026-11-10T10:00:00+01:00",
                },
                {
                    "id": "op-usd", "customer_id": "c1", "operation_type": "rental",
                    "status": "in_progress", "total_amount": 500, "currency": "USD",
                    "occurred_at": "2026-11-11T10:00:00+01:00",
                },
                {
                    "id": "op-cancelled", "customer_id": "c2", "operation_type": "service",
                    "status": "cancelled", "total_amount": 900, "currency": "XAF",
                    "occurred_at": "2026-11-12T10:00:00+01:00",
                },
            ],
            "payments": [
                {
                    "operation_id": "op-xaf", "direction": "payment", "amount": 600,
                    "currency": "XAF", "status": "confirmed",
                    "created_at": "2026-11-10T11:00:00+01:00",
                    "confirmed_at": "2026-11-10T11:00:00+01:00",
                },
                {
                    "operation_id": "op-xaf", "direction": "refund", "amount": 100,
                    "currency": "XAF", "status": "confirmed",
                    "created_at": "2026-11-12T11:00:00+01:00",
                    "confirmed_at": "2026-11-12T11:00:00+01:00",
                },
                {
                    "operation_id": "op-xaf", "direction": "payment", "amount": 300,
                    "currency": "XAF", "status": "pending",
                    "created_at": "2026-11-13T11:00:00+01:00",
                    "confirmed_at": None,
                },
                {
                    "operation_id": "op-usd", "direction": "payment", "amount": 100,
                    "currency": "USD", "status": "confirmed",
                    "created_at": "2026-11-15T11:00:00+01:00",
                    "confirmed_at": "2026-11-15T11:00:00+01:00",
                },
                {
                    "operation_id": "op-usd", "direction": "payment", "amount": 999,
                    "currency": "EUR", "status": "confirmed",
                    "created_at": "2026-10-15T11:00:00+01:00",
                    "confirmed_at": "2026-10-15T11:00:00+01:00",
                },
            ],
            "operation_items": [
                {"operation_id": "op-xaf", "item_name": "Chemise", "quantity": "2", "line_total": 800},
                {"operation_id": "op-usd", "item_name": "Location véhicule", "quantity": "1", "line_total": 500},
            ],
            "catalog_items": [
                {"availability_status": "available", "is_published": True, "archived_at": None},
                {"availability_status": "sold_out", "is_published": False, "archived_at": None},
                {"availability_status": "available", "is_published": True, "archived_at": "2026-11-20T00:00:00+01:00"},
            ],
            "events": [{"id": "e1", "status": "published"}, {"id": "e2", "status": "completed"}],
            "ticket_orders": [
                {
                    "event_id": "e1", "quantity": 2, "total_amount": 8000, "currency": "XAF",
                    "payment_status": "paid", "created_at": "2026-11-17T10:00:00+01:00",
                    "paid_at": "2026-11-17T10:30:00+01:00",
                },
                {
                    "event_id": "e1", "quantity": 1, "total_amount": 4000, "currency": "XAF",
                    "payment_status": "payment_submitted", "created_at": "2026-11-18T10:00:00+01:00",
                    "paid_at": None,
                },
            ],
            "tickets": [
                {"event_id": "e1", "status": "checked_in", "issued_at": "2026-11-17T10:30:00+01:00", "checked_in_at": "2026-11-17T18:00:00+01:00"},
                {"event_id": "e1", "status": "valid", "issued_at": "2026-11-17T10:30:00+01:00", "checked_in_at": None},
            ],
            "ticket_types": [{"event_id": "e1", "quantity_total": 100, "is_active": True}],
            "assistant_workflows": [
                {"request_id": "r1", "workflow_status": "accepted", "created_at": "2026-11-19T10:00:00+01:00"}
            ],
            "assistant_conversations": [
                {"assistant_id": "a1", "created_at": "2026-11-20T10:00:00+01:00"}
            ],
            "assistant_available": True,
        }

        result = _aggregate(data, self.start, self.end, self.tz, self.business)

        self.assertEqual(result["customers"]["new_in_period"], 1)
        self.assertEqual(result["customers"]["prospects"], 1)
        self.assertEqual(result["customers"]["customers"], 1)
        self.assertEqual(result["customers"]["interactions_in_period"], 2)
        self.assertEqual(result["operations"]["total"], 3)
        self.assertEqual(result["operations"]["operation_value_by_currency"], {"XAF": 1000, "USD": 500})
        self.assertEqual(result["operations"]["most_sold_items"][0]["name"], "Location véhicule")

        finances = result["finances"]["by_currency"]
        self.assertEqual(set(finances), {"XAF", "USD"})
        self.assertEqual(finances["XAF"]["confirmed_inflow"], 600)
        self.assertEqual(finances["XAF"]["refunds"], 100)
        self.assertEqual(finances["XAF"]["net_collected"], 500)
        self.assertEqual(finances["XAF"]["pending_amount"], 300)
        self.assertEqual(finances["XAF"]["outstanding_balance"], 500)
        self.assertEqual(finances["USD"]["net_collected"], 100)
        self.assertEqual(finances["USD"]["outstanding_balance"], 400)

        self.assertEqual(result["catalog"]["active_items"], 2)
        self.assertEqual(result["catalog"]["published_items"], 1)
        self.assertEqual(result["ticketing"]["orders_created"], 2)
        self.assertEqual(result["ticketing"]["paid_orders_in_period"], 1)
        self.assertEqual(result["ticketing"]["tickets_paid"], 2)
        self.assertEqual(result["ticketing"]["entries_validated_in_period"], 1)
        self.assertEqual(result["ticketing"]["revenue_by_currency"], {"XAF": 8000})
        self.assertEqual(result["assistant"]["requests_in_period"], 1)
        self.assertEqual(result["assistant"]["conversations_in_period"], 1)
        self.assertFalse(result["privacy"]["ai_snapshot_contains_customer_identity"])

    def test_previous_period_comparison_keeps_currencies_separate(self):
        current = {
            "period": {"start": "2026-11-01", "end": "2026-11-30"},
            "operations": {"total": 3},
            "customers": {"new_in_period": 2},
            "ticketing": {"orders_created": 4},
            "finances": {"by_currency": {
                "XAF": {"net_collected": 500},
                "USD": {"net_collected": 100},
            }},
        }
        previous = {
            "period": {"start": "2026-10-02", "end": "2026-10-31"},
            "operations": {"total": 2},
            "customers": {"new_in_period": 1},
            "ticketing": {"orders_created": 2},
            "finances": {"by_currency": {
                "XAF": {"net_collected": 250},
                "EUR": {"net_collected": 75},
            }},
        }

        result = _compare_summaries(current, previous)

        self.assertEqual(result["metrics"]["operations"]["percentage_change"], 50.0)
        self.assertEqual(result["net_collected_by_currency"]["XAF"]["absolute_change"], 250)
        self.assertEqual(result["net_collected_by_currency"]["USD"]["previous_net_collected"], 0)
        self.assertEqual(result["net_collected_by_currency"]["EUR"]["current_net_collected"], 0)
        self.assertEqual(set(result["net_collected_by_currency"]), {"XAF", "USD", "EUR"})

    def test_period_is_limited_to_one_year(self):
        service = OriaCommerceActivityAnalyticsService(
            supabase_client=object(),
            commerce_service=FakeCommerceContext(),
        )
        with self.assertRaises(CommerceError):
            service.get_summary(
                "user-1", "business-1",
                date(2025, 1, 1), date(2026, 1, 2),
            )


if __name__ == "__main__":
    unittest.main()
