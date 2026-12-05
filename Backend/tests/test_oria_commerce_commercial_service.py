from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.services.oria_commerce_commercial_service import (
    OriaCommerceCommercialService,
    _amount,
    _period,
)
from app.services.oria_commerce_service import CommerceError


class FakeCommerce:
    def __init__(self, role: str = "owner", archived: bool = False):
        self.role = role
        self.archived = archived

    def get_context(self, user_id: str, business_id: str):
        return {
            "business": {"id": business_id, "name": "Activité test", "currency": "XAF",
                         "timezone": "Africa/Libreville", "archived_at": "2026-01-01" if self.archived else None},
            "member": {"role": self.role, "status": "active"},
        }


class OriaCommerceCommercialSummaryTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2026, 12, 1)
        self.end = date(2026, 12, 5)
        self.start_utc = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.end_utc = datetime(2026, 12, 6, tzinfo=timezone.utc)
        self.zone = ZoneInfo("Africa/Libreville")

    def build_summary(self):
        return OriaCommerceCommercialService._analyze_rows(
            business={"name": "Activité exemple", "currency": "XAF"},
            start=self.start,
            end=self.end,
            start_utc=self.start_utc,
            end_utc=self.end_utc,
            zone=self.zone,
            all_operations=[
                {"id":"op-old","customer_id":"customer-2","operation_type":"service","status":"in_progress","currency":"XAF","total_amount":5000,"occurred_at":"2026-11-28T10:00:00+00:00"},
                {"id":"op-xaf","customer_id":"customer-1","operation_type":"rental","status":"completed","currency":"XAF","total_amount":10000,"occurred_at":"2026-12-02T10:00:00+00:00"},
                {"id":"op-usd","customer_id":"customer-1","operation_type":"service","status":"in_progress","currency":"USD","total_amount":100,"occurred_at":"2026-12-03T10:00:00+00:00"},
                {"id":"op-ticket","customer_id":"customer-2","operation_type":"ticketing","status":"confirmed","currency":"XAF","total_amount":20000,"occurred_at":"2026-12-04T10:00:00+00:00"},
            ],
            customers=[
                {
                    "id": "customer-1",
                    "display_name": "Jean Mba",
                    "phone": "+241060000001",
                    "status": "customer",
                    "created_at": "2026-12-02T09:00:00+00:00",
                },
                {
                    "id": "customer-2",
                    "display_name": "Client prospect",
                    "email": "secret@example.test",
                    "status": "lead",
                    "created_at": "2026-11-28T09:00:00+00:00",
                },
            ],
            interactions=[
                {"id": "interaction-1", "activity_type": "call", "occurred_at": "2026-12-03T10:00:00+00:00"}
            ],
            operations=[
                {
                    "id": "op-xaf",
                    "customer_id": "customer-1",
                    "operation_type": "rental",
                    "status": "completed",
                    "currency": "XAF",
                    "total_amount": 10000,
                    "occurred_at": "2026-12-02T10:00:00+00:00",
                },
                {
                    "id": "op-usd",
                    "customer_id": "customer-1",
                    "operation_type": "service",
                    "status": "in_progress",
                    "currency": "USD",
                    "total_amount": 100,
                    "occurred_at": "2026-12-03T10:00:00+00:00",
                },
                {
                    "id": "op-ticket",
                    "customer_id": "customer-2",
                    "operation_type": "ticketing",
                    "status": "confirmed",
                    "currency": "XAF",
                    "total_amount": 20000,
                    "occurred_at": "2026-12-04T10:00:00+00:00",
                },
            ],
            operation_items=[
                {
                    "id": "line-1",
                    "operation_id": "op-xaf",
                    "catalog_item_id": "catalog-1",
                    "item_name": "Toyota Corolla",
                    "item_type": "rental",
                    "quantity": 3,
                    "line_total": 10000,
                },
            ],
            period_payments=[
                {
                    "id": "payment-xaf",
                    "operation_id": "op-xaf",
                    "direction": "payment",
                    "status": "confirmed",
                    "currency": "XAF",
                    "amount": 3000,
                    "confirmed_at": "2026-12-03T10:00:00+00:00",
                },
                {
                    "id": "payment-usd",
                    "operation_id": "op-usd",
                    "direction": "payment",
                    "status": "confirmed",
                    "currency": "USD",
                    "amount": 50,
                    "confirmed_at": "2026-12-04T10:00:00+00:00",
                },
                {
                    "id": "payment-ticket",
                    "operation_id": "op-ticket",
                    "direction": "payment",
                    "status": "confirmed",
                    "currency": "XAF",
                    "amount": 20000,
                    "confirmed_at": "2026-12-04T11:00:00+00:00",
                },
            ],
            all_operation_payments=[
                {
                    "id": "payment-xaf",
                    "operation_id": "op-xaf",
                    "direction": "payment",
                    "status": "confirmed",
                    "amount": 3000,
                    "confirmed_at": "2026-12-03T10:00:00+00:00",
                },
                {
                    "id": "payment-usd",
                    "operation_id": "op-usd",
                    "direction": "payment",
                    "status": "confirmed",
                    "amount": 50,
                    "confirmed_at": "2026-12-04T10:00:00+00:00",
                },
                {
                    "id": "payment-ticket",
                    "operation_id": "op-ticket",
                    "direction": "payment",
                    "status": "confirmed",
                    "amount": 20000,
                    "confirmed_at": "2026-12-04T11:00:00+00:00",
                },
            ],
            catalogue=[
                {"id": "catalog-1", "item_type": "product", "availability_status": "available", "quantity_available": 4},
                {"id": "catalog-2", "item_type": "product", "availability_status": "sold_out", "quantity_available": 0},
            ],
            events=[
                {"id": "event-1", "title": "After School Party", "currency": "XAF", "starts_at": "2026-12-04T19:00:00+00:00"}
            ],
            ticket_orders=[
                {
                    "id": "order-paid",
                    "event_id": "event-1",
                    "commerce_payment_id": "payment-ticket",
                    "quantity": 2,
                    "payment_status": "paid",
                    "currency": "XAF",
                },
                {
                    "id": "order-pending",
                    "event_id": "event-1",
                    "quantity": 1,
                    "payment_status": "payment_submitted",
                    "currency": "XAF",
                },
            ],
            checked_in_tickets=[
                {"id": "ticket-1", "event_id": "event-1", "status": "checked_in", "checked_in_at": "2026-12-04T20:00:00+00:00"}
            ],
            assistants=[{"id": "assistant-1", "name": "Assistant Boutique"}],
            workflows=[
                {"request_id": "request-1", "workflow_status": "accepted", "created_at": "2026-12-04T09:00:00+00:00"}
            ],
            conversations=[
                {"id": "conversation-1"}, {"id": "conversation-2"}
            ],
        )

    def test_reader_can_view_summary_context_but_cannot_generate_paid_analysis(self):
        service = OriaCommerceCommercialService(object(), commerce_service=FakeCommerce("reader"))
        self.assertEqual(service._context(
            "11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222",
        )["role"], "reader")
        with self.assertRaises(CommerceError):
            service._context(
                "11111111-1111-4111-8111-111111111111",
                "22222222-2222-4222-8222-222222222222",
                write=True,
            )

    def test_archived_activity_keeps_historic_read_access_but_blocks_paid_analysis(self):
        service = OriaCommerceCommercialService(object(), commerce_service=FakeCommerce("owner", archived=True))
        self.assertEqual(service._context(
            "11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222",
        )["role"], "owner")
        with self.assertRaises(CommerceError):
            service._context(
                "11111111-1111-4111-8111-111111111111",
                "22222222-2222-4222-8222-222222222222",
                write=True,
            )

    def test_period_uses_activity_timezone_and_rejects_more_than_one_year(self):
        start, end, lower, upper, zone = _period("2026-12-01", "2026-12-05", "Africa/Libreville")
        self.assertEqual(start, self.start)
        self.assertEqual(end, self.end)
        self.assertEqual(zone.key, "Africa/Libreville")
        self.assertLess(lower, upper)
        with self.assertRaises(Exception):
            _period("2025-01-01", "2026-12-31", "Africa/Libreville")

    def test_currency_buckets_never_merge_xaf_and_usd(self):
        result = self.build_summary()
        buckets = result["finances"]["by_currency"]
        self.assertEqual(set(buckets), {"XAF", "USD"})
        self.assertEqual(buckets["XAF"]["collected_total"], "23000")
        self.assertEqual(buckets["XAF"]["refunds_total"], "0")
        self.assertEqual(buckets["XAF"]["net_collected_total"], "23000")
        self.assertEqual(buckets["USD"]["collected_total"], "50")

    def test_crm_operations_and_outstanding_balances_are_aggregated_without_pii(self):
        result = self.build_summary()
        self.assertEqual(result["crm"]["customers_total"], 2)
        self.assertEqual(result["crm"]["new_customers"], 1)
        self.assertEqual(result["crm"]["prospects"], 1)
        self.assertEqual(result["crm"]["recurring_customers"], 1)
        self.assertEqual(result["crm"]["interactions"], 1)
        self.assertEqual(result["operations"]["total"], 3)
        self.assertEqual(result["operations"]["completed"], 1)
        self.assertEqual(result["finances"]["by_currency"]["XAF"]["outstanding_total"], "12000")
        self.assertEqual(result["finances"]["by_currency"]["USD"]["outstanding_total"], "50")
        self.assertEqual(int(result["finances"]["by_currency"]["XAF"]["outstanding_total"]), 12000)
        serialized = str(result)
        self.assertNotIn("Jean Mba", serialized)
        self.assertNotIn("+241060000001", serialized)
        self.assertNotIn("secret@example.test", serialized)

    def test_ticketing_is_included_once_and_has_check_in_metrics(self):
        result = self.build_summary()
        ticketing = result["ticketing"]
        self.assertEqual(ticketing["events"], 1)
        self.assertEqual(ticketing["orders_created"], 2)
        self.assertEqual(ticketing["paid_orders"], 1)
        self.assertEqual(ticketing["tickets_sold"], 2)
        self.assertEqual(ticketing["awaiting_payment_orders"], 1)
        self.assertEqual(ticketing["check_ins"], 1)
        self.assertEqual(ticketing["by_currency"]["XAF"]["collected_total"], "20000")
        # Universal financial total already includes the ticket payment once.
        self.assertEqual(result["finances"]["by_currency"]["XAF"]["collected_total"], "23000")

    def test_catalog_and_optional_assistant_metrics_are_scoped_and_aggregate(self):
        result = self.build_summary()
        self.assertEqual(result["catalog"]["items_total"], 2)
        self.assertEqual(result["catalog"]["sold_out"], 1)
        self.assertEqual(result["catalog"]["top_sellers"][0]["name"], "Toyota Corolla")
        self.assertTrue(result["assistant"]["available"])
        self.assertEqual(result["assistant"]["active_assistants"], 1)
        self.assertEqual(result["assistant"]["requests"], 1)
        self.assertEqual(result["assistant"]["conversations"], 2)
        self.assertNotIn("request_id", str(result["assistant"]))

    def test_money_format_is_integer_without_thousands_or_currency_merging(self):
        self.assertEqual(_amount(Decimal("120000")), "120000")


if __name__ == "__main__":
    unittest.main()
