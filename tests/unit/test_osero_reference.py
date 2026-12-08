from datetime import date
from decimal import Decimal

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.capital import collect
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.reference import document, expense_input


def get(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


def test_osero_reference_has_yield_only_and_the_approved_opening_and_expense_boundary():
    c = load("osero")
    doc = document(c, date(2026, 9, 30))
    assert amount(get(doc, "income", "investment.sparklend.usds")) == Decimal("72864.63")
    assert amount(get(doc, "income", "statement.net_income")) == Decimal("-136107.60")
    assert amount(get(doc, "cash", "reconciliation-gap")) == Decimal("3959.60")
    assert amount(get(doc, "balance", "equity.capital")) == Decimal("14095001")
    assert not any(r["id"] in {"revenue.services", "demand.gar"} for r in doc["income"])
    before = document(c, date(2026, 3, 31))
    assert get(before, "income", "expenses.total")["applicability"] == "not_applicable"
    assert get(before, "balance", "assets.cash")["applicability"] == "not_applicable"
    opening = document(c, date(2026, 6, 30))
    assert amount(get(opening, "balance", "equity.retained")) is not None
    partial_opening = document(c, date(2026, 6, 15))
    assert get(partial_opening, "balance", "assets.cash")["applicability"] == "not_applicable"
    source = expense_input(c, expenses("osero"))
    assert all(r["values"]["2026-03"] is None for r in source["lines"])


def test_confirmed_capital_excludes_unconfirmed_angels_and_covers_all_sff_grants():
    c = load("osero")
    assert collect(c, date(2026, 6, 30))["known_value"] == "13795001"
    assert collect(c, date(2026, 9, 30))["known_value"] == "14095001"
    assert "services_income_snapshot" not in c
    assert c["income_venues"][-1]["venue"] == "O4"
    assert c["income_venues"][-1]["first_activity"]["date"] == "2026-11-27"
    assert "base" in c["wallets"] and "base" in c["tokens"]


def test_future_base_venue_does_not_trigger_a_historical_stock_read(monkeypatch):
    from types import SimpleNamespace

    from settle.revenue.entity import stocks

    venue = SimpleNamespace(
        id="O4", reporting_view=SimpleNamespace(enabled=True), start_date=date(2026, 11, 27)
    )
    monkeypatch.setattr(stocks, "load_prime_by_id", lambda *a: SimpleNamespace(venues=[venue]))
    assert stocks.collect(load("osero"), date(2026, 10, 31), None, {"chains": {}}) == {}
