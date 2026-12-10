from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.oria_code_wallet_payments import (
    finalize_oria_code_topup_payment,
    is_oria_code_topup_payment,
    load_code_topup_offers,
)


def test_catalog_uses_fixed_commercial_config_and_five_chariow_products(monkeypatch):
    monkeypatch.setenv("ORIA_CODE_TOPUP_OFFERS_JSON", "this is intentionally ignored")
    offers = load_code_topup_offers()
    assert [(item["id"], item["amount_xaf"], item["credits"], item["chariow_product_id"]) for item in offers] == [
        ("decouverte", 2000, 8000, "prd_jtrml1nv"),
        ("builder", 5000, 20000, "prd_7gzz008m"),
        ("pro", 10000, 40000, "prd_0tsedrj2"),
        ("studio", 20000, 80000, "prd_ux7c9jk0"),
        ("business", 50000, 200000, "prd_wrwa39pl"),
    ]
    assert [item["product_key"] for item in offers] == [
        "oria_code_decouverte", "oria_code_builder", "oria_code_pro",
        "oria_code_studio", "oria_code_business",
    ]


def test_code_chariow_products_are_distinct_from_chat_products():
    from app.services.payment_service import CHARIOW_CODE_PRODUCTS, CHARIOW_PRODUCTS
    chat_ids = {value for value in CHARIOW_PRODUCTS.values() if value}
    code_ids = set(CHARIOW_CODE_PRODUCTS.values())
    assert len(code_ids) == 5
    assert not (chat_ids & code_ids)


def test_catalog_is_server_owned_and_does_not_accept_client_values():
    offers = load_code_topup_offers()
    assert all("amount_xaf" in offer and "credits" in offer for offer in offers)
    assert all(offer["amount_xaf"] >= 2000 for offer in offers)

def test_code_topup_detection_uses_server_transaction_metadata_only():
    tx = {"payment_type": "addon", "metadata": {"oria_code_topup": {"wallet_target": "oria_code"}}}
    assert is_oria_code_topup_payment(tx)
    assert not is_oria_code_topup_payment({"payment_type": "addon", "metadata": {}})
    assert not is_oria_code_topup_payment({"payment_type": "primary_pack", "metadata": {"oria_code_topup": {"wallet_target": "oria_code"}}})


class _Rpc:
    def __init__(self, result): self.result = result
    def execute(self): return SimpleNamespace(data=self.result, error=None)


class _Supabase:
    def __init__(self, result): self.result = result; self.calls = []
    def rpc(self, name, args): self.calls.append((name, args)); return _Rpc(self.result)


def _payment():
    return {
        "user_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "reference": "LBV-20261210010101-ABCDEF1234",
        "payment_type": "addon",
        "addon_id": "oria_code_starter",
        "credits": 7500,
        "metadata": {"oria_code_topup": {
            "wallet_target": "oria_code", "offer_id": "starter",
            "product_key": "oria_code_starter", "amount_xaf": 2000,
        }},
    }


def _event(amount=2000, product="oria_code_starter", wallet_marker="true", offer_id="starter"):
    return {
        "reference": "LBV-20261210010101-ABCDEF1234",
        "product_id": product,
        "amount": {"value": amount, "currency": "XAF"},
        "provider_transaction_id": "sale_test_123",
        "metadata": {"sale_custom_metadata": {
            "oria_code_wallet": wallet_marker,
            "oria_code_offer_id": offer_id,
        }},
    }


def test_signed_paid_sale_credits_only_code_wallet_idempotently():
    wallet = {"user_id": _payment()["user_id"], "balance_credits": 7500, "reserved_credits": 0}
    supabase = _Supabase({"wallet": wallet, "duplicate": False})
    tx = _payment()
    updated = {**tx, "status": "paid", "paid_at": "2026-12-10T01:00:00Z"}
    result = finalize_oria_code_topup_payment(
        supabase_client=supabase, payment_transaction=tx,
        updated_payment_transaction=updated, event=_event(), success=True,
    )
    assert result["processed"] is True
    assert result["credits_added"] == 7500
    assert supabase.calls[0][0] == "oria_code_wallet_admin_credit"
    assert supabase.calls[0][1]["p_amount"] == 7500
    assert supabase.calls[0][1]["p_user_id"] == tx["user_id"]


def test_duplicate_signed_sale_does_not_report_second_credit():
    supabase = _Supabase({"wallet": {"balance_credits": 7500}, "duplicate": True})
    tx = _payment()
    updated = {**tx, "status": "paid", "paid_at": "2026-12-10T01:00:00Z"}
    result = finalize_oria_code_topup_payment(
        supabase_client=supabase, payment_transaction=tx,
        updated_payment_transaction=updated, event=_event(), success=True,
    )
    assert result["processed"] is False
    assert result["credits_added"] == 0


@pytest.mark.parametrize("event", [
    _event(amount=2500),
    _event(product="oria_code_wrong"),
    _event(wallet_marker="false"),
    _event(offer_id="other"),
    {**_event(), "reference": "LBV-WRONG"},
    {**_event(), "amount": {"value": 2000, "currency": "USD"}},
])
def test_mismatched_signed_sale_is_rejected_before_credit(event):
    supabase = _Supabase({"wallet": {"balance_credits": 7500}, "duplicate": False})
    tx = _payment()
    updated = {**tx, "status": "paid", "paid_at": "2026-12-10T01:00:00Z"}
    with pytest.raises(HTTPException):
        finalize_oria_code_topup_payment(
            supabase_client=supabase, payment_transaction=tx,
            updated_payment_transaction=updated, event=event, success=True,
        )
    assert supabase.calls == []


def test_failed_sale_never_calls_credit_rpc():
    supabase = _Supabase(None)
    tx = _payment()
    result = finalize_oria_code_topup_payment(
        supabase_client=supabase, payment_transaction=tx,
        updated_payment_transaction={**tx, "status": "failed"},
        event={"reference": tx["reference"]}, success=False,
    )
    assert result["processed"] is False
    assert supabase.calls == []


def test_chariow_checkout_uses_code_specific_product_and_metadata(monkeypatch):
    from app.services import payment_service

    captured = {}

    class Response:
        status_code = 200
        text = "{}"
        ok = True

        @staticmethod
        def json():
            return {"data": {"step": "payment", "payment": {"checkout_url": "https://checkout.chariow.com/session/test"}}}

    def fake_post(url, *, headers, json, timeout):
        captured["url"] = url
        captured["payload"] = json
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setenv("CHARIOW_API", "test-api-key")
    monkeypatch.setattr(payment_service.requests, "post", fake_post)
    result = payment_service.create_chariow_checkout(
        product_id="oria_code_starter",
        reference_id="LBV-20261210010101-ABCDEF1234",
        email="test@example.com",
        chariow_product_id_override="prd_testcode123",
        extra_custom_metadata={
            "oria_code_wallet": "true",
            "oria_code_offer_id": "starter",
            "oria_code_credits": "7500",
        },
    )

    assert result["checkout_url"].startswith("https://")
    assert captured["payload"]["product_id"] == "prd_testcode123"
    assert captured["payload"]["custom_metadata"] == {
        "lbv_product_id": "oria_code_starter",
        "lbv_reference_id": "LBV-20261210010101-ABCDEF1234",
        "oria_code_wallet": "true",
        "oria_code_offer_id": "starter",
        "oria_code_credits": "7500",
    }
