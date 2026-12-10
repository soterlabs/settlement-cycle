from datetime import date
from decimal import Decimal

import pytest

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.capital import collect
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.reference import document


def metric(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


def test_obex_reference_scope_yield_capital_and_real_gaps():
    c = load("obex")
    d = document(c, date(2026, 9, 30))
    assert amount(metric(d, "income", "investment.maple_syrup_usdc")) == Decimal("1643357.65")
    assert amount(metric(d, "income", "statement.net_income")) == Decimal("480679.76")
    assert amount(metric(d, "income", "expenses.total")) == 0
    assert amount(metric(d, "balance", "assets.cash")) == Decimal("25134862.42")
    assert amount(metric(d, "balance", "assets.venue.V1")) > 400000000
    assert amount(metric(d, "balance", "equity.capital")) == 21000000
    assert amount(metric(d, "balance", "balance-gap")) == Decimal("-1.44")
    assert amount(metric(d, "cash", "reconciliation-gap")) == Decimal("-.11")
    assert len(c["wallets"]["ethereum"]) == 2
    assert not any(r["id"] == "demand.gar" for r in d["income"])
    assert collect(c, date(2026, 9, 30))["known_value"] == "21000000"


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
    rs, _ = income_rows(b, date(2026, 10, 31), c, expenses("obex"))
    assert len([r for r in rs if r["id"].startswith("investment.")]) == 1
    assert amount(next(r["metric"] for r in rs if r["id"] == "statement.net_interest_income")) == 40
    assert amount(next(r["metric"] for r in rs if r["id"] == "statement.net_income")) == 45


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


def test_reference_and_live_retained_earnings_share_one_closing_row():
    from copy import deepcopy
    from settle.revenue.entity.project import annual, known
    from settle.revenue.verification import digest

    historical = document(load("obex"), date(2026, 9, 30))
    later = deepcopy(historical)
    later.pop("accounting_reference")
    later.pop("statement_rows")
    later["cutoff"] = "2026-10-31"
    later["source_cutoffs"] = {k: "2026-10-31" for k in ["income", "cash", "balance"]}
    next(r for r in later["balance"] if r["id"] == "equity.retained")["metric"] = known("100")
    later["balance"].append(
        dict(
            id="equity.current",
            label="Current-year net income",
            metric=known("20"),
            parent=None,
            depth=1,
            kind=None,
            aggregation="last",
            check=False,
        )
    )
    rows = [
        dict(
            prime="obex",
            cutoff=d["cutoff"],
            policy_version=d["policy_version"],
            revision_id=digest(d),
            document_hash=digest(d),
            document=d,
            publication_order=i,
            computed_at="2026-12-08T00:00:00Z",
            code_version="test",
        )
        for i, d in enumerate([historical, later])
    ]
    result = annual("obex", 2026, date(2026, 10, 31), rows, "balance")
    assert not any(r["id"] == "equity.current" for r in result["lines"])
    assert (
        amount(
            next(r for r in result["lines"] if r["id"] == "equity.retained")["values"]["2026-10"]
        )
        == 120
    )
    assert (
        amount(next(r for r in later["balance"] if r["id"] == "equity.retained")["metric"]) == 100
    )
