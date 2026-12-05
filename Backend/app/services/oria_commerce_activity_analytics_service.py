"""Tenant-scoped, privacy-preserving ORIA Activité analytics."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.oria_commerce_service import CommerceError, OriaCommerceService

PAGE_SIZE = 1000
MAX_ROWS = 100000
MAX_PERIOD_DAYS = 366


def _decimal(value: Any) -> Decimal:
    try:
        result = Decimal(str(value or 0))
        return result if result.is_finite() else Decimal(0)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)


def _integer(value: Any) -> int:
    return int(_decimal(value))


def _iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _in_period(value: Any, start_utc: datetime, end_utc: datetime) -> bool:
    parsed = _iso_datetime(value)
    return parsed is not None and start_utc <= parsed < end_utc


def _day_key(value: Any, tz: ZoneInfo) -> str | None:
    parsed = _iso_datetime(value)
    return parsed.astimezone(tz).date().isoformat() if parsed else None


def _fetch_all(query: Any, label: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        try:
            response = query.range(offset, offset + PAGE_SIZE - 1).execute()
            batch = getattr(response, "data", None) or []
        except Exception as exc:
            raise CommerceError(503, f"Impossible de calculer le bilan ({label}).") from exc
        if not isinstance(batch, list) or any(not isinstance(item, dict) for item in batch):
            raise CommerceError(503, f"Les données du bilan ({label}) sont invalides.")
        rows.extend(batch)
        if len(rows) > MAX_ROWS:
            raise CommerceError(422, f"Le volume de données ({label}) dépasse la limite de calcul.")
        if len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return rows


def _fetch_table(
    client: Any,
    table: str,
    columns: str,
    business_id: str,
    *,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    date_column: str | None = None,
    label: str | None = None,
) -> list[dict[str, Any]]:
    query = client.table(table).select(columns).eq("business_id", business_id)
    if date_column and start_utc and end_utc:
        query = query.gte(date_column, start_utc.isoformat()).lt(date_column, end_utc.isoformat())
    return _fetch_all(query, label or table)


def _currency_bucket(target: dict[str, dict[str, int]], currency: str) -> dict[str, int]:
    code = str(currency or "XAF").upper()
    if code not in target:
        target[code] = {}
    return target[code]


def _percentage(current: int, previous: int) -> float | None:
    if previous == 0:
        return None if current == 0 else 100.0
    return round(((current - previous) / previous) * 100, 2)


def _aggregate(
    data: Mapping[str, Any],
    start_date: date,
    end_date: date,
    tz: ZoneInfo,
    business: Mapping[str, Any],
) -> dict[str, Any]:
    start_local = datetime.combine(start_date, time.min, tzinfo=tz)
    end_local = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)
    start_utc = start_local.astimezone(timezone.utc)
    end_utc = end_local.astimezone(timezone.utc)

    customers = data.get("customers", [])
    new_customers = [row for row in customers if _in_period(row.get("created_at"), start_utc, end_utc)]
    customer_statuses = Counter(str(row.get("status") or "unknown") for row in customers)
    activities = [
        row for row in data.get("activities", [])
        if _in_period(row.get("occurred_at"), start_utc, end_utc)
    ]
    activity_types = Counter(str(row.get("activity_type") or "other") for row in activities)

    operations = [
        row for row in data.get("operations", [])
        if _in_period(row.get("occurred_at"), start_utc, end_utc)
    ]
    operation_types = Counter(str(row.get("operation_type") or "other") for row in operations)
    operation_statuses = Counter(str(row.get("status") or "unknown") for row in operations)
    operation_ids = {str(row.get("id")) for row in operations if row.get("id")}
    operation_currencies: dict[str, int] = defaultdict(int)
    for operation in operations:
        if operation.get("status") not in {"draft", "cancelled"}:
            operation_currencies[str(operation.get("currency") or "XAF").upper()] += _integer(operation.get("total_amount"))

    all_payments = data.get("payments", [])
    confirmed_by_operation: dict[str, int] = defaultdict(int)
    finances: dict[str, dict[str, int]] = {}
    for payment in all_payments:
        if payment.get("status") == "confirmed":
            operation_id = str(payment.get("operation_id") or "")
            amount = _integer(payment.get("amount"))
            signed = amount if payment.get("direction") == "payment" else -amount
            if operation_id:
                confirmed_by_operation[operation_id] += signed

        if not _in_period(payment.get("confirmed_at") or payment.get("created_at"), start_utc, end_utc) and not (
            payment.get("status") in {"pending", "submitted"}
            and _in_period(payment.get("created_at"), start_utc, end_utc)
        ):
            continue

        currency = str(payment.get("currency") or "XAF").upper()
        bucket = finances.setdefault(currency, {
            "confirmed_inflow": 0,
            "refunds": 0,
            "net_collected": 0,
            "pending_amount": 0,
            "confirmed_payments": 0,
            "confirmed_refunds": 0,
            "outstanding_balance": 0,
            "operation_value": 0,
        })
        amount = _integer(payment.get("amount"))
        if payment.get("status") == "confirmed" and _in_period(payment.get("confirmed_at") or payment.get("created_at"), start_utc, end_utc):
            if payment.get("direction") == "refund":
                bucket["refunds"] += amount
                bucket["confirmed_refunds"] += 1
            else:
                bucket["confirmed_inflow"] += amount
                bucket["confirmed_payments"] += 1
        elif payment.get("status") in {"pending", "submitted"} and _in_period(payment.get("created_at"), start_utc, end_utc):
            if payment.get("direction") != "refund":
                bucket["pending_amount"] += amount

    for operation in operations:
        if operation.get("status") in {"draft", "cancelled"}:
            continue
        currency = str(operation.get("currency") or "XAF").upper()
        bucket = finances.setdefault(currency, {
            "confirmed_inflow": 0, "refunds": 0, "net_collected": 0,
            "pending_amount": 0, "confirmed_payments": 0, "confirmed_refunds": 0,
            "outstanding_balance": 0, "operation_value": 0,
        })
        total = _integer(operation.get("total_amount"))
        net_paid = confirmed_by_operation.get(str(operation.get("id") or ""), 0)
        bucket["outstanding_balance"] += max(0, total - net_paid)
        bucket["operation_value"] += total

    for bucket in finances.values():
        bucket["net_collected"] = bucket["confirmed_inflow"] - bucket["refunds"]

    operation_items = [
        row for row in data.get("operation_items", [])
        if str(row.get("operation_id") or "") in operation_ids
    ]
    sold_items: dict[str, dict[str, Any]] = {}
    for item in operation_items:
        name = str(item.get("item_name") or "Article non renseigné").strip()[:160]
        key = name.casefold()
        bucket = sold_items.setdefault(key, {"name": name, "quantity": Decimal(0), "amount": 0})
        bucket["quantity"] += _decimal(item.get("quantity"))
        bucket["amount"] += _integer(item.get("line_total"))
    top_items = sorted(
        sold_items.values(),
        key=lambda item: (item["quantity"], item["amount"]),
        reverse=True,
    )[:5]
    top_items = [{
        "name": item["name"],
        "quantity": float(item["quantity"]),
        "amount": item["amount"],
    } for item in top_items]

    catalog = [
        row for row in data.get("catalog_items", [])
        if not row.get("archived_at")
    ]
    availability = Counter(str(row.get("availability_status") or "unknown") for row in catalog)
    published = sum(1 for row in catalog if row.get("is_published") is True)

    events = data.get("events", [])
    orders = [
        row for row in data.get("ticket_orders", [])
        if _in_period(row.get("created_at"), start_utc, end_utc)
    ]
    paid_orders = [
        row for row in data.get("ticket_orders", [])
        if row.get("payment_status") == "paid"
        and _in_period(row.get("paid_at") or row.get("created_at"), start_utc, end_utc)
    ]
    ticket_types = data.get("ticket_types", [])
    ticket_rows = data.get("tickets", [])
    issued_tickets = [row for row in ticket_rows if _in_period(row.get("issued_at"), start_utc, end_utc)]
    checked_in_tickets = [
        row for row in ticket_rows
        if row.get("status") == "checked_in"
        and _in_period(row.get("checked_in_at"), start_utc, end_utc)
    ]
    ticket_revenue: dict[str, int] = defaultdict(int)
    for order in paid_orders:
        ticket_revenue[str(order.get("currency") or "XAF").upper()] += _integer(order.get("total_amount"))

    workflows = [
        row for row in data.get("assistant_workflows", [])
        if _in_period(row.get("created_at"), start_utc, end_utc)
    ]
    workflow_statuses = Counter(str(row.get("workflow_status") or "new") for row in workflows)
    conversations = [
        row for row in data.get("assistant_conversations", [])
        if _in_period(row.get("created_at"), start_utc, end_utc)
    ]

    recurring_counts = Counter(
        str(row.get("customer_id"))
        for row in operations
        if row.get("customer_id")
    )
    recurring_customers = sum(1 for count in recurring_counts.values() if count >= 2)

    trends: dict[str, dict[str, Any]] = {}
    cursor = start_date
    while cursor <= end_date:
        trends[cursor.isoformat()] = {
            "date": cursor.isoformat(),
            "operations": 0,
            "ticket_orders": 0,
            "net_collected_by_currency": {},
        }
        cursor += timedelta(days=1)

    for operation in operations:
        day = _day_key(operation.get("occurred_at"), tz)
        if day in trends:
            trends[day]["operations"] += 1
    for order in orders:
        day = _day_key(order.get("created_at"), tz)
        if day in trends:
            trends[day]["ticket_orders"] += 1
    for payment in all_payments:
        if payment.get("status") != "confirmed":
            continue
        payment_time = payment.get("confirmed_at") or payment.get("created_at")
        if not _in_period(payment_time, start_utc, end_utc):
            continue
        day = _day_key(payment_time, tz)
        if day in trends:
            currency = str(payment.get("currency") or "XAF").upper()
            amount = _integer(payment.get("amount"))
            signed = amount if payment.get("direction") == "payment" else -amount
            trend_bucket = trends[day]["net_collected_by_currency"]
            trend_bucket[currency] = trend_bucket.get(currency, 0) + signed

    summary = {
        "period": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "timezone": tz.key,
        },
        "activity": {
            "currency": str(business.get("currency") or "XAF").upper(),
            "business_type": business.get("business_type"),
        },
        "customers": {
            "total": len(customers),
            "new_in_period": len(new_customers),
            "prospects": customer_statuses.get("lead", 0),
            "customers": customer_statuses.get("customer", 0),
            "inactive": customer_statuses.get("inactive", 0),
            "archived": customer_statuses.get("archived", 0),
            "recurring_in_period": recurring_customers,
            "interactions_in_period": len(activities),
            "interactions_by_type": dict(activity_types),
        },
        "operations": {
            "total": len(operations),
            "by_type": dict(operation_types),
            "by_status": dict(operation_statuses),
            "operation_value_by_currency": dict(operation_currencies),
            "most_sold_items": top_items,
        },
        "finances": {"by_currency": finances},
        "catalog": {
            "active_items": len(catalog),
            "published_items": published,
            "availability": dict(availability),
        },
        "ticketing": {
            "events_total": len(events),
            "events_active": sum(1 for row in events if row.get("status") in {"draft", "published"}),
            "orders_created": len(orders),
            "paid_orders_in_period": len(paid_orders),
            "awaiting_payment_orders": sum(1 for row in orders if row.get("payment_status") in {"pending_payment", "payment_submitted"}),
            "tickets_reserved": sum(_integer(row.get("quantity")) for row in orders),
            "tickets_paid": sum(_integer(row.get("quantity")) for row in paid_orders),
            "tickets_issued_in_period": len(issued_tickets),
            "entries_validated_in_period": len(checked_in_tickets),
            "ticket_stock_total": sum(_integer(row.get("quantity_total")) for row in ticket_types if row.get("is_active") is True),
            "revenue_by_currency": dict(ticket_revenue),
        },
        "assistant": {
            "available": bool(data.get("assistant_available")),
            "conversations_in_period": len(conversations),
            "requests_in_period": len(workflows),
            "requests_by_status": dict(workflow_statuses),
        },
        "trends": list(trends.values()),
        "privacy": {
            "ai_snapshot_contains_customer_identity": False,
            "description": "Le bilan transmis au modèle IA contient uniquement des agrégats et des données commerciales non nominatives.",
        },
    }
    return summary


def _compare_summaries(current: Mapping[str, Any], previous: Mapping[str, Any]) -> dict[str, Any]:
    current_ops = int(current.get("operations", {}).get("total", 0))
    previous_ops = int(previous.get("operations", {}).get("total", 0))
    current_customers = int(current.get("customers", {}).get("new_in_period", 0))
    previous_customers = int(previous.get("customers", {}).get("new_in_period", 0))
    current_ticket_orders = int(current.get("ticketing", {}).get("orders_created", 0))
    previous_ticket_orders = int(previous.get("ticketing", {}).get("orders_created", 0))
    financials: dict[str, dict[str, int | float | None]] = {}
    c_finances = current.get("finances", {}).get("by_currency", {})
    p_finances = previous.get("finances", {}).get("by_currency", {})
    for currency in sorted(set(c_finances) | set(p_finances)):
        now = int(c_finances.get(currency, {}).get("net_collected", 0))
        before = int(p_finances.get(currency, {}).get("net_collected", 0))
        financials[currency] = {
            "current_net_collected": now,
            "previous_net_collected": before,
            "absolute_change": now - before,
            "percentage_change": _percentage(now, before),
        }
    return {
        "previous_period": {
            "start": previous.get("period", {}).get("start"),
            "end": previous.get("period", {}).get("end"),
        },
        "metrics": {
            "operations": {
                "current": current_ops,
                "previous": previous_ops,
                "absolute_change": current_ops - previous_ops,
                "percentage_change": _percentage(current_ops, previous_ops),
            },
            "new_customers": {
                "current": current_customers,
                "previous": previous_customers,
                "absolute_change": current_customers - previous_customers,
                "percentage_change": _percentage(current_customers, previous_customers),
            },
            "ticket_orders": {
                "current": current_ticket_orders,
                "previous": previous_ticket_orders,
                "absolute_change": current_ticket_orders - previous_ticket_orders,
                "percentage_change": _percentage(current_ticket_orders, previous_ticket_orders),
            },
        },
        "net_collected_by_currency": financials,
    }


class OriaCommerceActivityAnalyticsService:
    """Read-only analytics for one authorized business; no personal data is selected."""

    def __init__(self, supabase_client: Any, commerce_service: OriaCommerceService | None = None):
        self.client = supabase_client
        self.commerce_service = commerce_service or OriaCommerceService(supabase_client)

    def _load_data(
        self,
        business_id: str,
        owner_user_id: str,
        start_utc: datetime,
        end_utc: datetime,
    ) -> dict[str, Any]:
        client = self.client
        customers = _fetch_table(client, "oria_commerce_customers", "id,status,created_at", business_id, label="clients")
        activities = _fetch_table(
            client, "oria_commerce_customer_activities", "activity_type,occurred_at",
            business_id, start_utc=start_utc, end_utc=end_utc, date_column="occurred_at", label="interactions",
        )
        operations = _fetch_table(
            client, "oria_commerce_operations",
            "id,customer_id,operation_type,status,total_amount,currency,occurred_at",
            business_id, start_utc=start_utc, end_utc=end_utc, date_column="occurred_at", label="opérations",
        )
        payments = _fetch_table(
            client, "oria_commerce_payments",
            "operation_id,direction,amount,currency,status,confirmed_at,created_at",
            business_id, label="paiements",
        )
        operation_ids = [str(row["id"]) for row in operations if row.get("id")]
        if operation_ids:
            query = (
                client.table("oria_commerce_operation_items")
                .select("operation_id,item_name,quantity,line_total")
                .eq("business_id", business_id)
                .in_("operation_id", operation_ids)
            )
            operation_items = _fetch_all(query, "articles vendus")
        else:
            operation_items = []

        catalog_items = _fetch_table(
            client, "oria_commerce_catalog_items",
            "availability_status,is_published,archived_at",
            business_id, label="catalogue",
        )
        events = _fetch_table(
            client, "oria_commerce_events", "id,status",
            business_id, label="événements",
        )
        ticket_orders = _fetch_table(
            client, "oria_commerce_ticket_orders",
            "event_id,quantity,total_amount,currency,payment_status,created_at,paid_at",
            business_id, label="commandes de billets",
        )
        tickets = _fetch_table(
            client, "oria_commerce_tickets", "event_id,status,issued_at,checked_in_at",
            business_id, label="billets",
        )
        ticket_types = _fetch_table(
            client, "oria_commerce_ticket_types", "event_id,quantity_total,is_active",
            business_id, label="stocks de billets",
        )
        assistant_workflows = _fetch_table(
            client, "oria_commerce_assistant_request_workflows",
            "request_id,workflow_status,created_at",
            business_id, start_utc=start_utc, end_utc=end_utc, date_column="created_at",
            label="demandes Assistant",
        )

        assistants: list[dict[str, Any]] = []
        try:
            query = (
                client.table("oria_assistants").select("id")
                .eq("owner_user_id", owner_user_id)
                .eq("commerce_business_id", business_id)
                .is_("archived_at", "null")
            )
            assistants = _fetch_all(query, "assistants liés")
        except Exception:
            assistants = []
        assistant_ids = [str(row["id"]) for row in assistants if row.get("id")]
        assistant_conversations: list[dict[str, Any]] = []
        if assistant_ids:
            try:
                query = (
                    client.table("oria_assistant_conversations")
                    .select("assistant_id,created_at")
                    .in_("assistant_id", assistant_ids)
                    .gte("created_at", start_utc.isoformat())
                    .lt("created_at", end_utc.isoformat())
                )
                assistant_conversations = _fetch_all(query, "conversations Assistant")
            except Exception:
                assistant_conversations = []

        return {
            "customers": customers,
            "activities": activities,
            "operations": operations,
            "payments": payments,
            "operation_items": operation_items,
            "catalog_items": catalog_items,
            "events": events,
            "ticket_orders": ticket_orders,
            "tickets": tickets,
            "ticket_types": ticket_types,
            "assistant_workflows": assistant_workflows,
            "assistant_conversations": assistant_conversations,
            "assistant_available": bool(assistants),
        }

    def get_summary(
        self,
        user_id: str,
        business_id: str,
        start_date: date,
        end_date: date,
        *,
        compare: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(start_date, date) or not isinstance(end_date, date):
            raise CommerceError(422, "La période du bilan est invalide.")
        if end_date < start_date:
            raise CommerceError(422, "La date de fin doit être égale ou postérieure à la date de début.")
        days = (end_date - start_date).days + 1
        if days > MAX_PERIOD_DAYS:
            raise CommerceError(422, "Le bilan est limité à 366 jours par période.")

        context = self.commerce_service.get_context(user_id, business_id)
        business = context.get("business") if isinstance(context.get("business"), dict) else context
        timezone_name = str(business.get("timezone") or "Africa/Libreville")
        try:
            tz = ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError as exc:
            raise CommerceError(422, "Le fuseau horaire de l'activité est invalide.") from exc

        def make_snapshot(period_start: date, period_end: date) -> dict[str, Any]:
            local_start = datetime.combine(period_start, time.min, tzinfo=tz)
            local_end = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=tz)
            start_utc = local_start.astimezone(timezone.utc)
            end_utc = local_end.astimezone(timezone.utc)
            data = self._load_data(
                business_id,
                str(business.get("owner_user_id") or user_id),
                start_utc,
                end_utc,
            )
            return _aggregate(data, period_start, period_end, tz, business)

        summary = make_snapshot(start_date, end_date)
        if compare:
            previous_end = start_date - timedelta(days=1)
            previous_start = previous_end - timedelta(days=days - 1)
            previous = make_snapshot(previous_start, previous_end)
            summary["comparison"] = _compare_summaries(summary, previous)
        return summary


def get_owner_activity_summary(
    user_id: str,
    business_id: str,
    start_date: date,
    end_date: date,
    *,
    compare: bool = True,
) -> dict[str, Any]:
    from app.core.supabase import supabase
    return OriaCommerceActivityAnalyticsService(supabase).get_summary(
        user_id, business_id, start_date, end_date, compare=compare
    )
