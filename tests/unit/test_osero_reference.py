from datetime import date

from settle.revenue.entity.capital import collect
from settle.revenue.entity.config import load


def get(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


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
