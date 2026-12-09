"""Keel's business scope and post-wind-down entitlements use original sources."""

from datetime import date
from decimal import Decimal

from settle.revenue.entity.build import income_rows
from settle.revenue.entity.config import expenses, load
from tests.unit.test_entity_reporting import find


def test_keel_demand_scope_excludes_sky_funded_expenses_and_preserves_runoff():
    c = load("keel")
    for month, dr in [("2026-07", "4227.11"), ("2026-09", "0.00")]:
        cutoff = date.fromisoformat(month + "-31") if month.endswith("07") else date(2026, 9, 30)
        rows, _ = income_rows({"lines": []}, cutoff, c, expenses("keel"))
        cell = find(rows, "demand.distribution_rewards")
        if month == "2026-07":
            assert Decimal(cell["value"]) == Decimal(dr)
        else:
            assert cell["applicability"] == "not_applicable"
        assert find(rows, "expenses.total")["value"] == "0"
        assert not any(r["id"].startswith(("investment.", "funding.")) for r in rows)
    assert c["operating_costs_scope"] == "sky-funded-excluded"
    assert len(c["wallets"]["ethereum"]) == 2
