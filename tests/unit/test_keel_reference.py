from datetime import date
from decimal import Decimal

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.reference import document, expense_input


def metric(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


def test_keel_approved_perimeter_start_and_sky_funded_expense_exclusion():
    c = load("keel")
    d = document(c, date(2026, 9, 30))
    assert amount(metric(d, "income", "expenses.total")) == 0
    assert amount(metric(d, "income", "demand.distribution_rewards")) == Decimal("-.19")
    assert amount(metric(d, "income", "statement.net_income")) == 31472
    assert amount(metric(d, "balance", "assets.cash")) == Decimal("10259825.51")
    assert amount(metric(d, "balance", "equity.capital")) == 10000000
    assert amount(metric(d, "balance", "equity.retained")) == Decimal("291298.51")
    assert amount(metric(d, "balance", "balance-gap")) == -1
    assert amount(metric(d, "cash", "reconciliation-gap")) == 0
    assert set(c["wallets"]["ethereum"]) == {
        "0x355cd90ecb1b409fdf8b64c4473c3b858da2c310",
        "0xa5139956ec99ae2e51ea39d0b57c42b6d8db0758",
    }
    assert not c.get("unconfigured_cash_scopes")
    assert not any(r["id"] == "demand.gar" for r in d["income"])
    opening = document(c, date(2026, 2, 28))
    assert metric(opening, "income", "statement.net_income")["applicability"] == "not_applicable"
    assert amount(metric(opening, "balance", "assets.cash")) == Decimal("2.51")
    assert (
        metric(document(c, date(2026, 1, 31)), "balance", "assets.cash")["applicability"]
        == "not_applicable"
    )
    inp = expense_input(c, expenses("keel"))
    assert all(r["values"]["2026-01"] is None for r in inp["lines"])


def test_keel_post_wind_down_income_and_gap_are_not_erased():
    c = load("keel")
    d = document(c, date(2026, 7, 31))
    assert amount(metric(d, "income", "demand.distribution_rewards")) == Decimal("4227.47")
    assert amount(metric(d, "income", "statement.net_income")) == 36231
    assert amount(metric(d, "cash", "reconciliation-gap")) == -1
