from decimal import Decimal

from app.services.oria_assistant_commercial_service import _theoretical_gain_by_currency
from app.services.oria_assistant_requests_service import _escape_request_search_term


def test_theoretical_gains_include_open_and_won_but_exclude_lost_and_keep_currencies_separate():
    sales = [
        {"outcome": "open", "currency": "XAF", "quoted_amount": "1000"},
        {"outcome": "won", "currency": "XAF", "quoted_amount": "2500"},
        {"outcome": "lost", "currency": "XAF", "quoted_amount": "99000"},
        {"outcome": "open", "currency": "EUR", "quoted_amount": "15.50"},
    ]

    result = _theoretical_gain_by_currency(sales)

    assert result == {"XAF": Decimal("3500"), "EUR": Decimal("15.50")}


def test_theoretical_gains_do_not_invent_amounts_when_quote_is_missing():
    assert _theoretical_gain_by_currency([
        {"outcome": "won", "currency": "XAF", "quoted_amount": None},
        {"outcome": "lost", "currency": "XAF", "quoted_amount": "700"},
    ]) == {"XAF": Decimal("0")}


def test_request_search_escapes_postgrest_filter_syntax_and_like_wildcards():
    escaped = _escape_request_search_term(r'50% "offre", (test)_\folder')
    assert r"\\" in escaped
    assert r"\%" in escaped
    assert r'\"' in escaped
    assert r"\," in escaped
    assert r"\(" in escaped and r"\)" in escaped
    assert r"\_" in escaped
