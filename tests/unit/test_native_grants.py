"""Grant terms drive expense; no claimed-token amounts or monthly targets."""

from datetime import date
from decimal import Decimal as D

from settle.revenue.entity.build import balance_rows, cash_rows, income_rows, row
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


def test_grove_awards_keep_opening_vesting_and_booked_own_token_costs_separate():
    c = load("grove")
    expense = expenses("grove")
    cutoffs = [date(2026, m, d) for m, d in enumerate([31, 28, 31, 30, 31, 30, 31, 31, 30], 1)]
    base = {
        "lines": [
            dict(
                id="statement.net_revenue",
                label="Net revenue",
                values={str(end)[:7]: known("0") for end in cutoffs},
            )
        ]
    }
    income = {str(end)[:7]: income_rows(base, end, c, expense)[0] for end in cutoffs}
    cutoff = cutoffs[-1]
    assert (
        accrued(c["contributor_grant"], date(2025, 12, 31))["grant_cumulative_value_usd"]
        == "843205.17"
    )

    def balance(day):
        return balance_rows(
            None,
            {},
            day,
            [row("measured-cash", "Cash", known("0"))],
            c,
            known("0"),
            known("0"),
            {},
            income_by_month=income,
        )

    rows = balance(cutoff)
    opening = find(rows, "equity.retained")
    assert opening["value"] == "-1702377.35"
    assert opening["quality"] == "estimate"
    assert opening["basis"] == "authored_provisional_opening_pending_independent_replay"
    contributor = D(find(rows, "equity.token_awards.contributor")["value"])
    incentives = D(find(rows, "equity.token_awards.incentives")["value"])
    listing = D(find(rows, "equity.token_awards.listing")["value"])
    assert incentives == D("1117761.35645")
    assert listing == D("575791.6")
    assert D(find(rows, "equity.token_awards")["value"]) == contributor + incentives + listing

    # A new mixed listing expense needs its own review before it becomes equity.
    income["2026-10"] = [
        row("expenses.liquidity", "Listing costs", known("900")),
        row("expenses.prime_token", "Prime token incentives", known("0")),
    ]
    later = balance(date(2026, 10, 31))
    assert find(later, "equity.token_awards.listing")["status"] == "partial"
    assert D(find(later, "equity.token_awards.listing")["known_value"]) == listing


def test_obex_opening_is_an_approved_estimate():
    c = load("obex")
    rows = balance_rows(
        None,
        {},
        date(2026, 11, 30),
        [row("measured-cash", "Cash", known("0"))],
        c,
        known("0"),
        known("0"),
        {},
    )
    opening = find(rows, "equity.retained")
    assert opening["value"] == "442280.81"
    assert opening["quality"] == "estimate"
    assert "https://github.com/soterlabs/settlement-cycle/pull/315" in opening["source_paths"]
