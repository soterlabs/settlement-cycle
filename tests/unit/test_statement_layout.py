"""The Sheet layout pass over the approved dashboard statements (accounting-reference 505f039)."""

import json
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from settle.revenue import approved_dashboard as approved
from settle.revenue import statement_layout as layout
from settle.revenue.cash_flow.model import amount

ROOT = Path(__file__).resolve().parents[2] / "reporting-publications"
# The last release before the layout: its statements are immutable, so the pass is tested against them.
BEFORE = "93ab3716cce312009bcb53f87fd0bbbc25bfc8292fc804225b9869d3711b7755"


@pytest.fixture(scope="module")
def before():
    manifest = approved.release_manifest(ROOT, BEFORE)
    return {
        (row["prime"], row["view"]): json.loads(
            (ROOT / "statements" / f"{row['revision']}.json").read_bytes()
        )["report"]
        for row in manifest["statements"]
    }


@pytest.fixture(scope="module")
def after(before):
    return {
        (prime, view): layout.apply(view, prime, deepcopy(report))
        for (prime, view), report in before.items()
    }


def lines(report):
    return {line["id"]: line for line in report["lines"]}


def cells(line):
    return {month: amount(cell) for month, cell in line["values"].items()}


def add(*values):
    with localcontext() as ctx:
        ctx.prec = 100
        return sum(values, Decimal(0))


def same(a, b):
    """Equal to well below a cent: the rollups carry many digits, not all of them."""
    return abs(add(a, -b)) < Decimal("1e-9")


def elapsed(report):
    return [p["key"] for p in report["periods"] if p["state"] != "future"]


def test_no_total_or_figure_moves_except_the_regrouped_lines(before, after):
    regrouped = {
        ("grove", "balance-sheet"): {"liabilities.payables"},
        ("spark", "cash-flow"): {"non-cash", "other-non-cash", "payables"},
    }
    for scope, report in before.items():
        new = lines(after[scope])
        for line in report["lines"]:
            if line["id"] in regrouped.get(scope, ()):
                continue
            assert cells(new[line["id"]]) == cells(line), (scope, line["id"])
            assert amount(new[line["id"]]["total"]) == amount(line["total"]), (scope, line["id"])


def test_applying_the_layout_twice_changes_nothing(after):
    for (prime, view), report in after.items():
        again = layout.apply(view, prime, deepcopy(report))
        assert again == report, (prime, view)


def test_every_statement_still_projects(after):
    from settle.revenue import dashboard_publications as candidates

    manifest = approved.release_manifest(ROOT, BEFORE)
    for row in manifest["statements"]:
        report = deepcopy(after[row["prime"], row["view"]])
        candidates.project(
            report, row["prime"], candidates.YEAR, row["view"], date.fromisoformat(row["as_of"])
        )


def test_income_rows_follow_the_sheet(after):
    for (prime, view), report in after.items():
        if view != "income":
            continue
        assert report["statement_rows"][0]["label"] == "Revenue", prime
        labels = [row["label"] for row in report["statement_rows"]]
        order = [
            "Net interest income",
            "Noninterest revenue",
            "Net operating revenue",
            "Total net revenue",
            "Total expenses",
            "Net income",
        ]
        present = [label for label in labels if label in order]
        assert present == [label for label in order if label in present], prime
        assert {
            "Noninterest revenue",
            "Net operating revenue",
            "Total net revenue",
            "Net income",
        } <= set(present)


def test_income_subtotals_restate_the_old_noninterest_line(before, after):
    for (prime, view), report in after.items():
        if view != "income":
            continue
        new = lines(report)
        old = lines(before[prime, view])
        other = new.get(layout.OTHER_INCOME)
        for month in elapsed(report):
            noninterest = amount(new[layout.NONINTEREST]["values"][month])
            moved = amount(other["values"][month]) if other else Decimal(0)
            previous = amount(old["statement.noninterest_income"]["values"][month])
            if None not in (noninterest, moved, previous):
                assert same(add(noninterest, moved), previous), (prime, month)
            operating = amount(new[layout.NET_OPERATING]["values"][month])
            revenue = amount(new["statement.net_revenue"]["values"][month])
            if None not in (operating, moved, revenue):
                assert same(add(operating, moved), revenue), (prime, month)


def test_entity_incentives_expense_holds_distribution_rewards_paid(after):
    for (prime, view), report in after.items():
        if view != "income" or not report.get("entity_reporting"):
            continue
        rows = {row["id"]: row for row in report["statement_rows"]}
        assert rows["expenses.distribution"]["parent"] == "incentives", prime
        assert (
            rows["expenses.distribution"]["label"] == "Distribution Rewards (DR) paid to partners"
        )
        new = lines(report)
        for month in elapsed(report):
            parts = [
                amount(new[m]["values"][month])
                for m in ("expenses.incentives", "expenses.distribution")
                if m in new
            ]
            total = amount(new[layout.INCENTIVES]["values"][month])
            if total is not None and None not in parts:
                assert total == add(*parts), (prime, month)


def test_statements_without_the_sheet_rows_are_left_as_they_are(before, after):
    for scope in (
        ("keel", "balance-sheet"),
        ("skybase", "balance-sheet"),
        ("spark", "balance-sheet"),
    ):
        assert after[scope] == before[scope], scope
