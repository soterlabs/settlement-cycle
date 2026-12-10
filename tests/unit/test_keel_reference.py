"""Keel's business scope and post-wind-down entitlements use original sources."""

from datetime import date
from decimal import Decimal

from settle.revenue.entity.build import income_rows
from settle.revenue.entity.config import expenses, load
from tests.unit.test_entity_reporting import find


def test_keel_demand_scope_excludes_sky_funded_expenses_and_preserves_runoff():
    c = load("keel")
    for month, dr in [("2026-07", "4227.47"), ("2026-09", "-.19")]:
        cutoff = date.fromisoformat(month + "-31") if month.endswith("07") else date(2026, 9, 30)
        rows, _ = income_rows({"lines": []}, cutoff, c, expenses("keel"))
        cell = find(rows, "demand.distribution_rewards")
        assert Decimal(cell["value"]) == Decimal(dr)
        assert find(rows, "expenses.total")["value"] == "0"
        assert not any(r["id"].startswith(("investment.", "funding.")) for r in rows)
    assert c["operating_costs_scope"] == "sky-funded-excluded"
    assert len(c["wallets"]["ethereum"]) == 2


def test_keel_posted_corrections_are_earned_in_original_month_not_payment_month():
    c = load("keel")
    for month in ["2026-03", "2026-04", "2026-05", "2026-06"]:
        result = c["posted_demand"][month]
        parts = result["components"]
        assert any(p.get("source_topic") == 28150 for p in parts)
        if month != "2026-06":
            assert any(p.get("source_topic") == 28037 for p in parts)
        assert Decimal(result["value"]) == sum(Decimal(p["value"]) for p in parts)
    assert len(c["posted_demand"]["2026-07"]["components"]) == 1
