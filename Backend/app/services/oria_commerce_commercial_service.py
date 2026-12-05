"""Business-wide commercial analytics for ORIA Activity, independent from ORIA Assistant."""
from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from app.services.oria_commerce_service import CommerceError, OriaCommerceService

logger = logging.getLogger("oria.commerce.commercial")
PAGE_SIZE = 1000
MAX_PERIOD_DAYS = 366
WRITE_ROLES = {"owner", "admin", "operator"}


def _rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return [value] if isinstance(value, dict) else []


def _first(value: Any) -> dict[str, Any] | None:
    items = _rows(value)
    return items[0] if items else None


def _uuid(value: Any, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {label} invalide.") from exc


def _decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _amount(value: Decimal) -> str:
    return format(value.quantize(Decimal("1")), "f")


def _timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _inside(value: Any, start: datetime, end_exclusive: datetime) -> bool:
    parsed = _timestamp(value)
    return bool(parsed and start <= parsed < end_exclusive)


def _date_label(value: Any, zone: ZoneInfo) -> str | None:
    parsed = _timestamp(value)
    return parsed.astimezone(zone).date().isoformat() if parsed else None


def _period(start_date: str, end_date: str, timezone_name: str) -> tuple[date, date, datetime, datetime, ZoneInfo]:
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except (TypeError, ValueError):
        raise CommerceError(422, "Format de date invalide. Utilise AAAA-MM-JJ.") from None
    if end < start:
        raise CommerceError(422, "La date de fin doit être égale ou postérieure à la date de début.")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise CommerceError(422, "La période du bilan ne peut pas dépasser 366 jours.")
    try:
        zone = ZoneInfo(timezone_name or "Africa/Libreville")
    except (ZoneInfoNotFoundError, ValueError):
        raise CommerceError(409, "Le fuseau horaire de cette activité est invalide.") from None
    start_utc = datetime.combine(start, time.min, tzinfo=zone).astimezone(timezone.utc)
    end_utc = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    return start, end, start_utc, end_utc, zone


class OriaCommerceCommercialService:
    """Tenant-scoped summary and billed AI reports for a selected activity."""

    def __init__(self, supabase_client: Any, commerce_service: OriaCommerceService | None = None):
        self.client = supabase_client
        self.commerce_service = commerce_service or OriaCommerceService(supabase_client)

    def _context(self, user_id: str, business_id: str, *, write: bool = False) -> dict[str, Any]:
        context = self.commerce_service.get_context(user_id, business_id)
        member = context.get("member") if isinstance(context.get("member"), dict) else {}
        role = member.get("role")
        if not role or member.get("status") != "active":
            raise CommerceError(403, "Accès refusé à cette activité.")
        business = context.get("business") if isinstance(context.get("business"), dict) else context
        if write and role not in WRITE_ROLES:
            raise CommerceError(403, "Ton rôle ne permet pas de générer une interprétation IA.")
        if write and business.get("archived_at"):
            raise CommerceError(409, "Cette activité est archivée et son bilan est en lecture seule.")
        return {"role": role, "business": business}

    def _fetch_rows(self, table: str, filters: list[tuple[str, str, Any]], columns: str = "*") -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        offset = 0
        try:
            while True:
                query = self.client.table(table).select(columns)
                for method, column, value in filters:
                    query = getattr(query, method)(column, value)
                response = query.range(offset, offset + PAGE_SIZE - 1).execute()
                batch = _rows(getattr(response, "data", None))
                output.extend(batch)
                if len(batch) < PAGE_SIZE:
                    break
                offset += PAGE_SIZE
            return output
        except Exception as exc:
            logger.exception("ORIA commercial summary query failed (table=%s)", table)
            raise CommerceError(503, "Impossible de calculer le bilan de cette activité pour le moment.") from exc

    def _fetch_optional(self, table: str, filters: list[tuple[str, str, Any]], columns: str = "*") -> list[dict[str, Any]]:
        try:
            return self._fetch_rows(table, filters, columns)
        except CommerceError:
            logger.warning("Optional ORIA Assistant metrics unavailable (table=%s)", table)
            return []

    def _fetch_by_ids(
        self, table: str, business_id: str, column: str, values: list[str], columns: str = "*",
        extra_filters: list[tuple[str, str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        unique = list(dict.fromkeys(values))
        for index in range(0, len(unique), 100):
            batch = unique[index:index + 100]
            filters = [("eq", "business_id", business_id), ("in_", column, batch), *(extra_filters or [])]
            output.extend(self._fetch_rows(table, filters, columns))
        return output

    @staticmethod
    def _analyze_rows(
        *,
        business: dict[str, Any],
        start: date,
        end: date,
        start_utc: datetime,
        end_utc: datetime,
        zone: ZoneInfo,
        customers: list[dict[str, Any]],
        interactions: list[dict[str, Any]],
        operations: list[dict[str, Any]],
        all_operations: list[dict[str, Any]],
        operation_items: list[dict[str, Any]],
        period_payments: list[dict[str, Any]],
        all_operation_payments: list[dict[str, Any]],
        catalogue: list[dict[str, Any]],
        events: list[dict[str, Any]],
        ticket_orders: list[dict[str, Any]],
        checked_in_tickets: list[dict[str, Any]],
        assistants: list[dict[str, Any]],
        workflows: list[dict[str, Any]],
        conversations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        active_customers = [row for row in customers if row.get("status") != "archived"]
        new_customers = [row for row in active_customers if _inside(row.get("created_at"), start_utc, end_utc)]
        interaction_types = Counter(str(row.get("activity_type") or "other") for row in interactions)
        operation_statuses = Counter(str(row.get("status") or "unknown") for row in operations)
        operation_types = Counter(str(row.get("operation_type") or "other") for row in operations)
        op_by_id = {str(row.get("id")): row for row in all_operations if row.get("id")}
        currency_values: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for operation in operations:
            currency = str(operation.get("currency") or business.get("currency") or "XAF").upper()
            bucket = currency_values[currency]
            if operation.get("status") != "cancelled":
                bucket["planned_total"] += _decimal(operation.get("total_amount"))
                bucket["operations_count"] += Decimal("1")

        period_paid_by_operation: dict[str, Decimal] = defaultdict(Decimal)
        period_refunds_by_operation: dict[str, Decimal] = defaultdict(Decimal)
        confirmed_payment_ids: set[str] = set()
        for payment in all_operation_payments:
            if payment.get("status") != "confirmed":
                continue
            if not _inside(payment.get("confirmed_at"), datetime.min.replace(tzinfo=timezone.utc), end_utc):
                continue
            op_id = str(payment.get("operation_id") or "")
            amount = _decimal(payment.get("amount"))
            if payment.get("direction") == "refund":
                period_refunds_by_operation[op_id] += amount
            else:
                period_paid_by_operation[op_id] += amount
            confirmed_payment_ids.add(str(payment.get("id") or ""))

        for operation in all_operations:
            op_id = str(operation.get("id") or "")
            if operation.get("status") == "cancelled":
                continue
            currency = str(operation.get("currency") or business.get("currency") or "XAF").upper()
            paid = period_paid_by_operation.get(op_id, Decimal("0")) - period_refunds_by_operation.get(op_id, Decimal("0"))
            balance = max(_decimal(operation.get("total_amount")) - paid, Decimal("0"))
            currency_values[currency]["outstanding_total"] += balance

        ticket_order_ids = {str(row.get("id")) for row in ticket_orders if row.get("id")}
        for payment in period_payments:
            if payment.get("status") != "confirmed" or not _inside(payment.get("confirmed_at"), start_utc, end_utc):
                continue
            currency = str(payment.get("currency") or business.get("currency") or "XAF").upper()
            bucket = currency_values[currency]
            amount = _decimal(payment.get("amount"))
            if payment.get("direction") == "refund":
                bucket["refunds_total"] += amount
            else:
                bucket["collected_total"] += amount

        advances_by_currency: dict[str, Decimal] = defaultdict(Decimal)
        for payment in period_payments:
            if payment.get("status") != "confirmed" or payment.get("direction") != "payment":
                continue
            if not _inside(payment.get("confirmed_at"), start_utc, end_utc):
                continue
            op_id = str(payment.get("operation_id") or "")
            operation = op_by_id.get(op_id)
            if operation and operation.get("status") != "cancelled":
                net_paid = period_paid_by_operation.get(op_id, Decimal("0")) - period_refunds_by_operation.get(op_id, Decimal("0"))
                if net_paid < _decimal(operation.get("total_amount")):
                    currency = str(payment.get("currency") or operation.get("currency") or "XAF").upper()
                    advances_by_currency[currency] += _decimal(payment.get("amount"))
        for currency, amount in advances_by_currency.items():
            currency_values[currency]["advances_received"] += amount

        finance_by_currency: dict[str, dict[str, str | int]] = {}
        for currency, values in sorted(currency_values.items()):
            gross_collected = values.get("collected_total", Decimal("0"))
            refunds = values.get("refunds_total", Decimal("0"))
            finance_by_currency[currency] = {
                "operations_count": int(values.get("operations_count", Decimal("0"))),
                "planned_total": _amount(values.get("planned_total", Decimal("0"))),
                "collected_total": _amount(gross_collected),
                "refunds_total": _amount(refunds),
                "net_collected_total": _amount(gross_collected - refunds),
                "advances_received": _amount(values.get("advances_received", Decimal("0"))),
                "outstanding_total": _amount(values.get("outstanding_total", Decimal("0"))),
            }

        operation_customer_counts = Counter(
            str(row.get("customer_id")) for row in operations
            if row.get("customer_id") and row.get("status") != "cancelled"
        )
        repeats = sum(1 for value in operation_customer_counts.values() if value >= 2)
        crm = {
            "customers_total": len(active_customers),
            "new_customers": len(new_customers),
            "prospects": sum(1 for row in active_customers if row.get("status") == "lead"),
            "active_customers": sum(1 for row in active_customers if row.get("status") == "customer"),
            "inactive_customers": sum(1 for row in active_customers if row.get("status") == "inactive"),
            "recurring_customers": repeats,
            "interactions": len(interactions),
            "interactions_by_type": dict(sorted(interaction_types.items())),
        }
        operations_summary = {
            "total": len(operations),
            "completed": int(operation_statuses.get("completed", 0)),
            "in_progress": int(operation_statuses.get("in_progress", 0)),
            "cancelled": int(operation_statuses.get("cancelled", 0)),
            "draft": int(operation_statuses.get("draft", 0)),
            "by_type": dict(sorted(operation_types.items())),
            "by_status": dict(sorted(operation_statuses.items())),
        }

        seller_totals: dict[tuple[str, str, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for item in operation_items:
            operation = op_by_id.get(str(item.get("operation_id") or ""))
            if not operation or operation.get("status") == "cancelled":
                continue
            if not item.get("catalog_item_id"):
                continue
            currency = str(operation.get("currency") or business.get("currency") or "XAF").upper()
            key = (str(item.get("item_name") or "Article"), str(item.get("item_type") or "product"), currency)
            seller_totals[key]["quantity"] += _decimal(item.get("quantity"))
            seller_totals[key]["revenue"] += _decimal(item.get("line_total"))
        top_sellers = []
        for (name, item_type, currency), values in seller_totals.items():
            top_sellers.append({
                "name": name,
                "item_type": item_type,
                "currency": currency,
                "quantity_sold": _amount(values.get("quantity", Decimal("0"))),
                "sales_total": _amount(values.get("revenue", Decimal("0"))),
            })
        top_sellers.sort(key=lambda row: Decimal(row["sales_total"]), reverse=True)
        active_catalogue = [row for row in catalogue if not row.get("archived_at")]
        catalog_summary = {
            "items_total": len(active_catalogue),
            "products": sum(1 for row in active_catalogue if row.get("item_type") == "product"),
            "services": sum(1 for row in active_catalogue if row.get("item_type") == "service"),
            "sold_out": sum(1 for row in active_catalogue if row.get("availability_status") == "sold_out" or (row.get("quantity_available") is not None and int(row.get("quantity_available") or 0) == 0)),
            "limited": sum(1 for row in active_catalogue if row.get("availability_status") == "limited"),
            "unavailable": sum(1 for row in active_catalogue if row.get("availability_status") == "unavailable"),
            "top_sellers": top_sellers[:10],
        }

        event_ids = {str(row.get("id")) for row in events if row.get("id")}
        paid_orders = [row for row in ticket_orders if row.get("payment_status") == "paid"]
        pending_orders = [row for row in ticket_orders if row.get("payment_status") in ("pending_payment", "payment_submitted")]
        refunded_orders = [row for row in ticket_orders if row.get("payment_status") == "refunded"]
        order_by_payment = {str(row.get("commerce_payment_id")): row for row in ticket_orders if row.get("commerce_payment_id")}
        ticket_money: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for payment in period_payments:
            order = order_by_payment.get(str(payment.get("id")))
            if not order or payment.get("status") != "confirmed" or not _inside(payment.get("confirmed_at"), start_utc, end_utc):
                continue
            currency = str(payment.get("currency") or order.get("currency") or "XAF").upper()
            if payment.get("direction") == "payment":
                ticket_money[currency]["collected_total"] += _decimal(payment.get("amount"))
            else:
                ticket_money[currency]["refunds_total"] += _decimal(payment.get("amount"))
        ticket_by_currency: dict[str, dict[str, Any]] = {}
        for currency in sorted({str(row.get("currency") or "XAF").upper() for row in ticket_orders} | set(ticket_money)):
            currency_orders = [row for row in ticket_orders if str(row.get("currency") or "XAF").upper() == currency]
            ticket_by_currency[currency] = {
                "orders_created": len(currency_orders),
                "tickets_reserved": sum(int(row.get("quantity") or 0) for row in currency_orders),
                "paid_orders": sum(1 for row in currency_orders if row.get("payment_status") == "paid"),
                "tickets_sold": sum(int(row.get("quantity") or 0) for row in currency_orders if row.get("payment_status") == "paid"),
                "awaiting_payment_orders": sum(1 for row in currency_orders if row.get("payment_status") in ("pending_payment", "payment_submitted")),
                "refunded_orders": sum(1 for row in currency_orders if row.get("payment_status") == "refunded"),
                "collected_total": _amount(ticket_money[currency].get("collected_total", Decimal("0"))),
                "refunds_total": _amount(ticket_money[currency].get("refunds_total", Decimal("0"))),
            }
        order_event_ids = {str(row.get("event_id")) for row in ticket_orders if row.get("event_id")}
        period_event_ids = {
            str(row.get("id")) for row in events
            if row.get("id") and _inside(row.get("starts_at"), start_utc, end_utc)
        }
        relevant_event_ids = order_event_ids | period_event_ids
        relevant_events = [row for row in events if str(row.get("id")) in relevant_event_ids]
        ticketing_summary = {
            "events": len(relevant_events),
            "orders_created": len(ticket_orders),
            "tickets_reserved": sum(int(row.get("quantity") or 0) for row in ticket_orders),
            "paid_orders": len(paid_orders),
            "tickets_sold": sum(int(row.get("quantity") or 0) for row in paid_orders),
            "awaiting_payment_orders": len(pending_orders),
            "refunded_orders": len(refunded_orders),
            "check_ins": len(checked_in_tickets),
            "by_currency": ticket_by_currency,
            "by_event": [
                {
                    "title": str(event.get("title") or "Événement"),
                    "starts_at": event.get("starts_at"),
                    "currency": str(event.get("currency") or "XAF").upper(),
                    "orders": sum(1 for row in ticket_orders if str(row.get("event_id")) == str(event.get("id"))),
                    "tickets_sold": sum(int(row.get("quantity") or 0) for row in ticket_orders if str(row.get("event_id")) == str(event.get("id")) and row.get("payment_status") == "paid"),
                    "check_ins": sum(1 for row in checked_in_tickets if str(row.get("event_id")) == str(event.get("id"))),
                }
                for event in relevant_events
            ],
            "revenue_basis": "Les encaissements billets sont déjà inclus une seule fois dans le grand livre universel des paiements.",
        }

        assistant_by_status = Counter(str(row.get("workflow_status") or "new") for row in workflows)
        assistant_summary = {
            "available": bool(assistants),
            "active_assistants": len(assistants),
            "conversations": len(conversations),
            "requests": len(workflows),
            "requests_by_status": dict(sorted(assistant_by_status.items())),
        }

        daily: dict[str, dict[str, int]] = {}
        def daily_bucket(day: str) -> dict[str, int]:
            return daily.setdefault(day, {"new_customers": 0, "operations": 0, "payments_confirmed": 0})
        for row in new_customers:
            day = _date_label(row.get("created_at"), zone)
            if day:
                daily_bucket(day)["new_customers"] += 1
        for row in operations:
            day = _date_label(row.get("occurred_at"), zone)
            if day:
                daily_bucket(day)["operations"] += 1
        for row in period_payments:
            if row.get("status") == "confirmed" and row.get("direction") == "payment" and _inside(row.get("confirmed_at"), start_utc, end_utc):
                day = _date_label(row.get("confirmed_at"), zone)
                if day:
                    daily_bucket(day)["payments_confirmed"] += 1

        return {
            "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": zone.key},
            "crm": crm,
            "operations": operations_summary,
            "finances": {
                "by_currency": finance_by_currency,
                "basis": "Seuls les paiements et remboursements confirmés sont comptabilisés. Les devises restent séparées.",
            },
            "catalog": catalog_summary,
            "ticketing": ticketing_summary,
            "assistant": assistant_summary,
            "trends": [{"date": key, **value} for key, value in sorted(daily.items())],
        }

    def _aggregate_range(
        self, business_id: str, business: dict[str, Any], start_date: str, end_date: str,
        *, include_assistant: bool = True,
    ) -> dict[str, Any]:
        start, end, start_utc, end_utc, zone = _period(start_date, end_date, str(business.get("timezone") or "Africa/Libreville"))
        base = [("eq", "business_id", business_id)]
        customers = self._fetch_rows("oria_commerce_customers", [*base, ("lt", "created_at", end_utc.isoformat())])
        interactions = self._fetch_rows("oria_commerce_customer_activities", [*base, ("gte", "occurred_at", start_utc.isoformat()), ("lt", "occurred_at", end_utc.isoformat())])
        operations = self._fetch_rows("oria_commerce_operations", [*base, ("gte", "occurred_at", start_utc.isoformat()), ("lt", "occurred_at", end_utc.isoformat())])
        all_operations = self._fetch_rows("oria_commerce_operations", [*base, ("lt", "occurred_at", end_utc.isoformat())])
        period_payments = self._fetch_rows("oria_commerce_payments", [*base, ("eq", "status", "confirmed"), ("gte", "confirmed_at", start_utc.isoformat()), ("lt", "confirmed_at", end_utc.isoformat())])
        op_ids = list({str(row.get("id")) for row in all_operations if row.get("id")} | {str(row.get("operation_id")) for row in period_payments if row.get("operation_id")})
        related_operations = self._fetch_by_ids("oria_commerce_operations", business_id, "id", op_ids) if op_ids else []
        op_map = {str(row.get("id")): row for row in [*all_operations, *related_operations] if row.get("id")}
        operation_items = self._fetch_by_ids("oria_commerce_operation_items", business_id, "operation_id", [str(row.get("id")) for row in operations if row.get("id")]) if operations else []
        all_operation_payments = self._fetch_by_ids(
            "oria_commerce_payments", business_id, "operation_id", list(op_map), extra_filters=[("lt", "created_at", end_utc.isoformat())]
        ) if op_map else []
        catalogue = self._fetch_rows("oria_commerce_catalog_items", base)
        # Orders and check-ins belong to the selected accounting period, even when the event itself
        # starts outside that period (e.g. tickets sold today for an event next month).
        events = self._fetch_rows("oria_commerce_events", base)
        event_ids = [str(row.get("id")) for row in events if row.get("id")]
        ticket_orders = self._fetch_by_ids(
            "oria_commerce_ticket_orders", business_id, "event_id", event_ids,
            extra_filters=[("gte", "created_at", start_utc.isoformat()), ("lt", "created_at", end_utc.isoformat())],
        ) if event_ids else []
        checked_in_tickets = self._fetch_by_ids(
            "oria_commerce_tickets", business_id, "event_id", event_ids,
            extra_filters=[("eq", "status", "checked_in"), ("gte", "checked_in_at", start_utc.isoformat()), ("lt", "checked_in_at", end_utc.isoformat())],
        ) if event_ids else []
        assistants = self._fetch_optional(
            "oria_assistants", [("eq", "commerce_business_id", business_id), ("is_", "archived_at", "null")], "id,name"
        ) if include_assistant else []
        assistant_ids = [str(row.get("id")) for row in assistants if row.get("id")]
        workflows = self._fetch_optional(
            "oria_commerce_assistant_request_workflows",
            [("eq", "business_id", business_id), ("gte", "created_at", start_utc.isoformat()), ("lt", "created_at", end_utc.isoformat())],
            "request_id,assistant_id,workflow_status,created_at",
        ) if assistants else []
        conversations = self._fetch_optional(
            "oria_assistant_conversations",
            [("in_", "assistant_id", assistant_ids), ("gte", "created_at", start_utc.isoformat()), ("lt", "created_at", end_utc.isoformat())],
            "id,assistant_id,created_at",
        ) if assistant_ids else []
        return self._analyze_rows(
            business=business,start=start,end=end,start_utc=start_utc,end_utc=end_utc,zone=zone,
            customers=customers,interactions=interactions,operations=operations,all_operations=all_operations,
            operation_items=operation_items,period_payments=period_payments,
            all_operation_payments=all_operation_payments,catalogue=catalogue,
            events=events,ticket_orders=ticket_orders,checked_in_tickets=checked_in_tickets,
            assistants=assistants,workflows=workflows,conversations=conversations,
        )

    def get_summary(
        self, user_id: str, business_id: str, *, start_date: str, end_date: str, compare: bool = True,
    ) -> dict[str, Any]:
        context = self._context(user_id, business_id)
        business = context["business"]
        _period(start_date, end_date, str(business.get("timezone") or "Africa/Libreville"))
        from app.services.oria_assistant_commercial_service import assistant_commercial_pack_eligible
        include_assistant = assistant_commercial_pack_eligible(user_id)
        current = self._aggregate_range(
            business_id, business, start_date, end_date, include_assistant=include_assistant,
        )
        current["activity"] = {
            "name": str(business.get("name") or "Activité"),
            "currency": str(business.get("currency") or "XAF"),
        }
        current["comparison"] = None
        if compare:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
            length = (end - start).days + 1
            previous_end = start - timedelta(days=1)
            previous_start = previous_end - timedelta(days=length - 1)
            previous = self._aggregate_range(
                business_id, business, previous_start.isoformat(), previous_end.isoformat(),
                include_assistant=include_assistant,
            )
            current["comparison"] = self._comparison(current, previous)
        return current

    @staticmethod
    def _comparison(current: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
        metrics = {
            "new_customers": (current["crm"]["new_customers"], previous["crm"]["new_customers"]),
            "operations": (current["operations"]["total"], previous["operations"]["total"]),
            "collected_by_currency": {},
        }
        currencies = set(current["finances"]["by_currency"]) | set(previous["finances"]["by_currency"])
        for currency in sorted(currencies):
            current_value = Decimal(current["finances"]["by_currency"].get(currency, {}).get("net_collected_total", "0"))
            previous_value = Decimal(previous["finances"]["by_currency"].get(currency, {}).get("net_collected_total", "0"))
            metrics["collected_by_currency"][currency] = {
                "current": _amount(current_value),
                "previous": _amount(previous_value),
                "absolute_change": _amount(current_value - previous_value),
                "percentage_change": None if previous_value == 0 else round(float((current_value - previous_value) / previous_value * 100), 2),
            }
        return {
            "previous_period": previous["period"],
            "new_customers": {
                "current": metrics["new_customers"][0],
                "previous": metrics["new_customers"][1],
                "absolute_change": metrics["new_customers"][0] - metrics["new_customers"][1],
            },
            "operations": {
                "current": metrics["operations"][0],
                "previous": metrics["operations"][1],
                "absolute_change": metrics["operations"][0] - metrics["operations"][1],
            },
            "net_collected_by_currency": metrics["collected_by_currency"],
        }

    def model_options(self, user_id: str, business_id: str) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        from app.services.oria_assistant_commercial_service import get_owner_commercial_model_options
        return get_owner_commercial_model_options(user_id)

    def list_reports(self, user_id: str, business_id: str, *, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        self._context(user_id, business_id)
        if not 1 <= limit <= 100 or offset < 0:
            raise CommerceError(422, "Pagination des bilans invalide.")
        try:
            response = (
                self.client.table("oria_commerce_commercial_reports").select("id,business_id,created_by_user_id,period_start,period_end,analysis_content,generated_at,created_at")
                .eq("business_id", business_id).order("created_at", desc=True)
                .range(offset, offset + limit - 1).execute()
            )
            return _rows(getattr(response, "data", None))
        except Exception as exc:
            logger.exception("ORIA Activity commercial report list failed")
            raise CommerceError(503, "Impossible de charger l'historique des bilans.") from exc

    def get_report(self, user_id: str, business_id: str, report_id: str) -> dict[str, Any]:
        self._context(user_id, business_id)
        report_id = _uuid(report_id, "bilan")
        try:
            response = (
                self.client.table("oria_commerce_commercial_reports").select("*")
                .eq("business_id", business_id).eq("id", report_id).limit(1).execute()
            )
            report = _first(getattr(response, "data", None))
        except Exception as exc:
            logger.exception("ORIA Activity commercial report lookup failed")
            raise CommerceError(503, "Impossible de charger ce bilan.") from exc
        if report is None:
            raise CommerceError(404, "Bilan commercial introuvable.")
        return report

    async def generate_report(
        self, user_id: str, business_id: str, *, start_date: str, end_date: str, model: str,
    ) -> dict[str, Any]:
        self._context(user_id, business_id, write=True)
        summary = self.get_summary(user_id, business_id, start_date=start_date, end_date=end_date, compare=True)
        # Explicit allow-list: this is the only information passed to the model.
        snapshot = {
            "period": summary["period"],
            "crm": summary["crm"],
            "operations": summary["operations"],
            "finances": summary["finances"],
            "catalog": summary["catalog"],
            "ticketing": summary["ticketing"],
            "assistant": summary["assistant"],
            "trends": summary["trends"],
            "comparison": summary["comparison"],
        }
        return await self._generate_billed_report(user_id, business_id, start_date, end_date, model, snapshot)

    async def _generate_billed_report(
        self, user_id: str, business_id: str, start_date: str, end_date: str,
        model: str, snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        import json
        from uuid import uuid4
        from app.services.oria_assistant_commercial_service import _resolve_billable_selection
        from app.route.ai import (
            ChatProvider, MODEL_OPENAI_IDS, OpenAIService, OpenRouterTokenBillingService,
            _calculate_real_chat_billing, _extract_classic_chat_result,
            _oria_openrouter_execute_classic, _oria_openrouter_preflight,
            _oria_openrouter_reserve, _oria_openrouter_service,
            _release_chat_reservation, _reserve_chat_credits, _settle_chat_reservation,
        )

        selection, wallet, action, repository = _resolve_billable_selection(user_id, model)
        report_id = str(uuid4())
        prompt = (
            "Tu es l'analyste commercial d'ORIA Activité. Analyse uniquement les agrégats calculés par ORIA. "
            "N'invente aucune vente, aucun paiement, aucune cause et aucun chiffre. "
            "Distingue ventes prévues, encaissements confirmés, remboursements et soldes restants. "
            "Respecte impérativement les devises séparément : n'additionne jamais deux monnaies différentes. "
            "Les billets sont déjà inclus dans le grand livre et ne doivent pas être comptés deux fois. "
            "Les données Assistant sont facultatives et ne doivent pas masquer les résultats de l'activité. "
            "Aucun nom, téléphone, e-mail ou dossier individuel client n'est fourni. "
            "Réponds en français avec Markdown : synthèse exécutive, diagnostic, tendances observées, "
            "points d'attention et recommandations hiérarchisées justifiées par les chiffres.\n\n"
            + json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        )
        try:
            response = self.client.table("oria_commerce_commercial_reports").insert({
                "id": report_id,
                "business_id": business_id,
                "created_by_user_id": user_id,
                "period_start": start_date,
                "period_end": end_date,
                "source_snapshot": snapshot,
                "analysis_content": {"status": "preparing", "provider": selection.provider.value, "model": selection.oria_model},
            }).select("*").execute()
            report = _first(getattr(response, "data", None))
            if report is None:
                raise RuntimeError("commercial_report_preinsert_missing")
        except Exception as exc:
            logger.exception("ORIA Activity commercial report preinsert failed")
            raise HTTPException(503, "Impossible de préparer l'enregistrement du bilan.") from exc

        billing_reference_id: str | None = None
        usage_payload: dict[str, Any] = {}
        actual_api_cost_xaf: Any = None
        total_cost_usd: Any = None
        credits_consumed = 0
        response_text = ""
        openrouter_service = None
        if selection.provider is ChatProvider.OPENROUTER:
            try:
                openrouter_service = _oria_openrouter_service()
                quote, attachments = _oria_openrouter_preflight(
                    service=openrouter_service, selection=selection, message=prompt,
                    history=[], attachments=[], web=False, reasoning_mode="balanced",
                    visual_mode=False, document_types=(), stream=False,
                )
                billing_reference_id = _oria_openrouter_reserve(
                    repository=repository, uid=user_id, action=action, quote=quote,
                )
                self._update_report(user_id, business_id, report_id, {
                    "status": "generating", "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                })
                provider_response, settlement, _ = await _oria_openrouter_execute_classic(
                    service=openrouter_service, selection=selection, repository=repository,
                    wallet=wallet, uid=user_id, action=action, quote=quote, attachments=attachments,
                    message=prompt, history=[], web=False, reasoning_mode="balanced",
                    visual_mode=False, is_trial_model=False, reservation_id=billing_reference_id,
                    document_types=(),
                )
                billing = OpenRouterTokenBillingService.calculate(provider_response)
                response_text = str(provider_response.get("message") or "").strip()
                usage_payload = billing.to_dict()
                actual_api_cost_xaf = str(billing.total_cost_xaf)
                total_cost_usd = str(billing.total_cost_usd)
                credits_consumed = int(settlement.cost)
            except HTTPException as exc:
                status = "insufficient_credits" if exc.status_code == 402 else "provider_error"
                self._update_report(user_id, business_id, report_id, {
                    "status": status, "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                    "error": str(exc.detail)[:300],
                })
                raise
            except Exception as exc:
                logger.exception("ORIA Activity OpenRouter report generation failed")
                self._update_report(user_id, business_id, report_id, {
                    "status": "reconciliation_required", "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                })
                raise HTTPException(503, "Le résultat OpenRouter doit être rapproché avant une nouvelle tentative.") from exc
        else:
            try:
                billing_reference_id, _reserved_credits, output_cap = _reserve_chat_credits(
                    repository=repository, authenticated_user_id=user_id, action=action,
                    model=model, message=prompt, history=[], attachments=[], web=False,
                    reasoning_mode="balanced", document_types=(), streaming=False,
                )
                self._update_report(user_id, business_id, report_id, {
                    "status": "generating", "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                })
            except HTTPException as exc:
                self._update_report(user_id, business_id, report_id, {
                    "status": "insufficient_credits" if exc.status_code == 402 else "reservation_failed",
                    "provider": selection.provider.value, "model": selection.oria_model,
                    "error": str(exc.detail)[:300],
                })
                raise
            try:
                provider_response = OpenAIService().chat(
                    model=MODEL_OPENAI_IDS[model], message=prompt, web=False,
                    attachments=[], history=[], reasoning_mode="balanced", visual_mode=False,
                    artifact_types=(), max_output_tokens=output_cap,
                )
            except Exception as exc:
                try:
                    _release_chat_reservation(repository=repository, authenticated_user_id=user_id, reservation_id=billing_reference_id)
                except Exception:
                    logger.exception("ORIA Activity report credit release failed")
                self._update_report(user_id, business_id, report_id, {
                    "status": "provider_rejected", "provider": selection.provider.value,
                    "model": selection.oria_model, "error": "appel fournisseur refusé",
                })
                raise HTTPException(502, "Le fournisseur IA n'a pas pu générer le bilan.") from exc
            try:
                response_text, credits, actual_api_cost_xaf = _extract_classic_chat_result(
                    response=provider_response, model=model, web=False, document_types=(),
                )
                billing = _calculate_real_chat_billing(
                    model=model, usage=provider_response.get("usage"),
                    web_search_calls=int(provider_response.get("web_search_calls") or 0),
                )
                usage_payload = provider_response.get("usage") or {}
                total_cost_usd = str(billing.total_cost_usd)
                actual_api_cost_xaf = str(actual_api_cost_xaf)
            except Exception as exc:
                self._update_report(user_id, business_id, report_id, {
                    "status": "reconciliation_required", "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                })
                raise HTTPException(503, "La réponse IA est reçue, mais son coût doit être rapproché.") from exc
            try:
                settlement, _ = _settle_chat_reservation(
                    repository=repository, wallet_before_reservation=wallet,
                    authenticated_user_id=user_id, reservation_id=billing_reference_id,
                    action=action, cost=int(credits), api_cost_xaf=actual_api_cost_xaf,
                    is_trial_model=False, model_id=model,
                )
                credits_consumed = int(settlement.cost)
            except Exception as exc:
                self._update_report(user_id, business_id, report_id, {
                    "status": "settlement_required", "provider": selection.provider.value,
                    "model": selection.oria_model, "billing_reference_id": billing_reference_id,
                })
                raise HTTPException(503, "Le rapport est généré, mais le règlement doit être rapproché.") from exc

        final_content = {
            "status": "completed", "markdown": response_text,
            "provider": selection.provider.value, "model": selection.oria_model,
            "provider_model": selection.api_model, "usage": usage_payload,
            "credits_consumed": credits_consumed,
            "actual_api_cost_xaf": str(actual_api_cost_xaf) if actual_api_cost_xaf is not None else None,
            "total_cost_usd": str(total_cost_usd) if total_cost_usd is not None else None,
            "billing_reference_id": billing_reference_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._update_report(user_id, business_id, report_id, final_content, generated_at=True)
        return {"success": True, "report": self.get_report(user_id, business_id, report_id)}

    def _update_report(
        self, user_id: str, business_id: str, report_id: str,
        analysis_content: dict[str, Any], *, generated_at: bool = False,
    ) -> None:
        values: dict[str, Any] = {"analysis_content": analysis_content, "updated_at": datetime.now(timezone.utc).isoformat()}
        if generated_at:
            values["generated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            self.client.table("oria_commerce_commercial_reports").update(values).eq("id", report_id).eq("business_id", business_id).eq("created_by_user_id", user_id).execute()
        except Exception as exc:
            logger.exception("ORIA Activity commercial report update failed")
            raise HTTPException(503, "Impossible d'enregistrer l'état du bilan commercial.") from exc
