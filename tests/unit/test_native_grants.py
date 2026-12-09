"""Grant terms drive expense; no claimed-token amounts or monthly targets."""

from datetime import date
from decimal import Decimal as D

from settle.revenue.entity.build import cash_rows, income_rows, row
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.grants import accrued
from settle.revenue.entity.project import known
from tests.unit.test_entity_reporting import config, evidence, find


def test_grove_grant_expense_follows_actual_service_days_and_remains_estimated():
    terms = load("grove")["contributor_grant"]
    jan = accrued(terms, date(2026, 1, 31))
    feb = accrued(terms, date(2026, 2, 28))
    per_day = D(terms["tokens"]) * D(terms["grant_price_usd"]) / terms["duration_days"]
    assert abs(D(jan["value"]) - per_day * 31) < D(".01")
    assert abs(D(feb["value"]) - per_day * 28) < D(".01")
    assert jan["quality"] == "estimate" and "no onchain vesting" in jan["reason"]
    assert accrued(terms, date(2025, 9, 30))["value"] == "0.00"
    assert accrued(terms, date(2030, 1, 31))["value"] == "0.00"


def test_grant_enters_compensation_operating_total_and_statement_once():
    c = load("grove")
    expense = expenses("grove")
    base = {
        "lines": [
            dict(
                id="statement.net_revenue",
                label="Total net revenue",
                values={"2026-01": known("0")},
            )
        ]
    }
    rows, _ = income_rows(base, date(2026, 1, 31), c, expense)
    cost = D(find(rows, "expenses.compensation.grv")["value"])
    without_grant = {k: v for k, v in c.items() if k != "contributor_grant"}
    baseline, _ = income_rows(base, date(2026, 1, 31), without_grant, expense)
    assert (
        D(find(rows, "expenses.operating")["value"])
        == D(find(baseline, "expenses.operating")["value"]) + cost
    )
    assert (
        D(find(rows, "expenses.total")["value"]) - D(find(baseline, "expenses.total")["value"])
        == cost
    )
    assert (
        find(rows, "expenses.total")["value"]
        == find(rows, "statement.noninterest_expense")["value"]
    )


def test_noncash_grant_is_added_back_once_without_becoming_a_cash_payment():
    c = config()
    income = [
        row(k, k, known(v))
        for k, v in [
            ("statement.net_income", "-15"),
            ("statement.net_revenue", "90"),
            ("statement.noninterest_expense", "105"),
            ("expenses.compensation.grv", "5"),
        ]
    ]
    rows, events, _ = cash_rows(evidence(c), income, c, {"records": []})
    assert find(rows, "expenses-booked")["value"] == "100"
    assert find(rows, "contributor-token-compensation")["value"] == "5"
    assert find(rows, "net-operating")["value"] == "0"
    assert find(rows, "expenses-paid")["value"] == "0"
    assert not events
