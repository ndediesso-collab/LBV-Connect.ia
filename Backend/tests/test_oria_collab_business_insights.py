from datetime import date, datetime, timezone

from app.services.oria_collab_business_insights import (
    aggregate_ticketing,
    business_insights_requested,
    resolve_period,
)


def test_business_context_only_triggers_for_business_intent():
    assert business_insights_requested("@Oria, fais le bilan des ventes et des billets.")
    assert business_insights_requested("@Oria, combien d'entrées ont été scannées ?")
    assert not business_insights_requested("@Oria, explique-moi la différence entre actif et passif.")
    assert not business_insights_requested("@Oria, bonjour !")


def test_resolve_period_supports_default_relative_and_explicit_dates():
    today = date(2026, 12, 3)
    assert resolve_period("@Oria, analyse les ventes", today) == (
        date(2026, 11, 4), date(2026, 12, 3)
    )
    assert resolve_period("@Oria, ventes des dernières 7 jours", today) == (
        date(2026, 11, 27), date(2026, 12, 3)
    )
    assert resolve_period("@Oria, bilan du 2026-11-01 au 2026-11-30", today) == (
        date(2026, 11, 1), date(2026, 11, 30)
    )


def test_resolve_period_rejects_inverted_or_invalid_ranges():
    from fastapi import HTTPException
    import pytest

    with pytest.raises(HTTPException) as inverted:
        resolve_period("du 2026-12-03 au 2026-12-01")
    assert inverted.value.status_code == 422

    with pytest.raises(HTTPException) as invalid:
        resolve_period("bilan du 2026-13-40")
    assert invalid.value.status_code == 422


def test_ticketing_aggregates_sales_payment_and_checkin_timestamps_separately():
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = datetime(2026, 12, 4, tzinfo=timezone.utc)
    events = [
        {"id": "event-xaf", "title": "Concert XAF", "slug": "concert-xaf", "currency": "XAF"},
        {"id": "event-usd", "title": "Show USD", "slug": "show-usd", "currency": "USD"},
    ]
    orders = [
        {
            "id": "order-paid-created", "event_id": "event-xaf", "currency": "XAF",
            "quantity": 2, "total_amount": 5000, "payment_status": "paid",
            "created_at": "2026-12-01T10:00:00+00:00",
            "paid_at": "2026-12-01T10:05:00+00:00",
        },
        {
            "id": "order-old-paid-now", "event_id": "event-xaf", "currency": "XAF",
            "quantity": 1, "total_amount": 2500, "payment_status": "paid",
            "created_at": "2026-11-20T10:00:00+00:00",
            "paid_at": "2026-12-02T10:05:00+00:00",
        },
        {
            "id": "order-pending", "event_id": "event-usd", "currency": "USD",
            "quantity": 3, "total_amount": 15, "payment_status": "pending_payment",
            "created_at": "2026-12-02T11:00:00+00:00",
            "paid_at": None,
        },
        {
            "id": "order-paid-later", "event_id": "event-xaf", "currency": "XAF",
            "quantity": 2, "total_amount": 4000, "payment_status": "paid",
            "created_at": "2026-12-02T12:00:00+00:00",
            "paid_at": "2026-12-05T10:00:00+00:00",
        },
    ]
    checkins = [
        {
            "id": "ticket-in-range", "event_id": "event-xaf", "status": "checked_in",
            "checked_in_at": "2026-12-02T18:00:00+00:00",
        },
        {
            "id": "ticket-out-of-range", "event_id": "event-xaf", "status": "checked_in",
            "checked_in_at": "2026-12-05T18:00:00+00:00",
        },
        {
            "id": "ticket-not-scanned", "event_id": "event-usd", "status": "paid",
            "checked_in_at": "2026-12-02T18:00:00+00:00",
        },
        {
            "id": "ticket-usd-in-range", "event_id": "event-usd", "status": "checked_in",
            "checked_in_at": "2026-12-03T18:00:00+00:00",
        },
    ]

    result = aggregate_ticketing(events, orders, checkins, start, end)

    assert result["orders_created"] == 3
    assert result["paid_orders"] == 2
    assert result["tickets_paid"] == 3
    assert result["tickets_checked_in"] == 2
    assert result["awaiting_payment_orders"] == 1
    assert result["by_currency"]["XAF"]["collected_total"] == 7500
    assert result["by_currency"]["USD"]["collected_total"] == 0
    assert result["by_currency"]["USD"]["pending_total"] == 15
    assert result["period_attribution"]["revenue_collected"] == "paid_at"
    assert result["period_attribution"]["attendance"] == "checked_in_at"
    assert all("buyer_phone" not in row and "payer_phone" not in row for row in result["by_event"])
