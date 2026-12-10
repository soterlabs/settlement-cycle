from datetime import date

import pytest

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.config import expenses, load


def metric(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


def test_later_obex_uses_existing_native_yield_and_does_not_duplicate_principal():
    from settle.revenue.entity.build import income_rows

    b = {}
    b["lines"] = [
        dict(
            id=k,
            label=k,
            values={
                "2026-10": dict(
                    value=v,
                    known_value=None,
                    status="available",
                    unit="USD",
                    recognition="accrual",
                    quality="supported",
                    source_paths=[],
                )
            },
        )
        for k, v in [
            ("investment.maple_syrup_usdc", "120"),
            ("funding.sky.net", "80"),
            ("demand.agent_rate", "5"),
            ("demand.distribution_rewards", "0"),
        ]
    ]
    c = load("obex")
    c.pop("monthly_income")
    c.pop("posted_demand")
    rs, _ = income_rows(b, date(2026, 10, 31), c, expenses("obex"))
    assert len([r for r in rs if r["id"].startswith("investment.")]) == 1
    assert amount(next(r["metric"] for r in rs if r["id"] == "statement.net_interest_income")) == 40
    assert amount(next(r["metric"] for r in rs if r["id"] == "statement.net_income")) == 45


def test_obex_corrected_posted_entitlement_is_agent_rate_without_fake_dr():
    from settle.revenue.entity.build import income_rows

    c = load("obex")
    rows, _ = income_rows({"lines": []}, date(2026, 6, 30), c, expenses("obex"))
    indexed = {r["id"]: r["metric"] for r in rows}
    assert indexed["demand.agent_rate"]["value"] == c["posted_demand"]["2026-06"]["value"]
    assert indexed["demand.distribution_rewards"]["value"] == "0"
    corrections = c["posted_demand"]["2026-06"]["components"]
    assert any(p.get("source_topic") == 28150 for p in corrections)


def test_cash_equivalent_shares_are_never_silently_priced_at_par():
    from settle.revenue.entity.build import cash_rows
    from tests.unit.test_entity_reporting import config, evidence

    c = config()
    e = evidence(c)
    t = next(iter(c["tokens"]["ethereum"]))
    c["tokens"]["ethereum"][t]["cash_vault"] = True
    e["chains"]["ethereum"]["balances"][0]["closing"] = "1000000"
    with pytest.raises(ValueError, match="underlying valuation"):
        cash_rows(e, [], c, {"records": []})
