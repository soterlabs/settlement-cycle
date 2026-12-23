"""The Sheet layout pass over the approved dashboard statements (accounting-reference 505f039)."""

import json
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from settle.revenue import approved_dashboard as approved
from settle.revenue import statement_layout as layout
from settle.revenue.balance_sheet import combine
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
        ("grove", "balance-sheet"): {
            "liabilities.payables",
            "assets.other",
            "reference.balance.oa.other",
        },
        ("keel", "balance-sheet"): {"assets.other"},
        ("skybase", "balance-sheet"): {"assets.other"},
        ("spark", "balance-sheet"): {"allocations", "allocations.morpho", "savings_idle"},
        ("spark", "cash-flow"): {"non-cash", "other-non-cash", "payables"},
    }
    for scope, report in before.items():
        new = lines(after[scope])
        for line in report["lines"]:
            if line["id"] in regrouped.get(scope, ()) or line["id"] in layout.SPARK_RETIRED:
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
        rows = report["statement_rows"]
        end = next((i for i, row in enumerate(rows) if row["id"] == "adjusted"), len(rows))
        labels = [row["label"] for row in rows[:end]]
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


def test_spark_cash_flow_moves_interest_owed_to_users_into_payables(before, after):
    old = lines(before["spark", "cash-flow"])
    new = lines(after["spark", "cash-flow"])
    ids = [line["id"] for line in after["spark", "cash-flow"]["lines"]]
    owed = new[layout.INTEREST_OWED]
    assert owed["parent"] == "payables" and owed["label"] == "Interest owed to users"
    assert ids.index(layout.INTEREST_OWED) + 1 == ids.index("savings-interest-paid")
    assert new["savings-interest-paid"]["label"] == "Interest paid to users"
    assert cells(owed) == cells(old["other-non-cash"])
    for month in elapsed(after["spark", "cash-flow"]):
        assert new["other-non-cash"]["values"][month]["status"] == "unavailable"
        for key in ("net-operating", "net-cash-change"):
            assert amount(new[key]["values"][month]) == amount(old[key]["values"][month])
    assert new["net-cash-change"]["label"] == layout.NET_CASH_CHANGE


def test_grove_other_payables_sit_inside_accounts_payable(before, after):
    old = lines(before["grove", "balance-sheet"])
    new = lines(after["grove", "balance-sheet"])
    assert new["liabilities.other"]["parent"] == "liabilities.payables"
    assert new["liabilities.other"]["label"] == "Other payables"
    for month in elapsed(after["grove", "balance-sheet"]):
        parts = [
            amount(old[k]["values"][month]) for k in ("liabilities.payables", "liabilities.other")
        ]
        if None not in parts:
            assert amount(new["liabilities.payables"]["values"][month]) == add(*parts), month
        assert amount(new["liabilities.total"]["values"][month]) == amount(
            old["liabilities.total"]["values"][month]
        )


def test_equity_of_which_rows_split_total_equity(after):
    for prime in ("grove", "obex", "osero"):
        report = after[prime, "balance-sheet"]
        new = lines(report)
        for month in elapsed(report):
            parts = [
                amount(new[k]["values"][month])
                for k in ("equity.of_which.subproxy", "equity.of_which.other")
            ]
            total = amount(new["equity.total"]["values"][month])
            if total is not None and None not in parts:
                assert add(*parts) == total, (prime, month)
            if parts[0] is None or total is None:  # one side unknown: no split shown
                assert parts[1] is None, (prime, month)
    # Obex and Osero have no SubProxy cash for November: neither row shows an amount.
    for prime in ("obex", "osero"):
        new = lines(after[prime, "balance-sheet"])
        assert new["equity.of_which.other"]["values"]["2026-11"]["status"] == "unavailable"


def test_months_a_statement_does_not_cover_are_not_applicable_throughout(before, after):
    """Osero's statements start in July 2026 (its balance sheet on 30 June). Before that every row
    is not applicable, the projection's Cost of capital and the Of which rows included."""
    for (prime, view), report in after.items():
        if view == "cash-flow" or not report.get("entity_reporting"):
            continue
        new = lines(report)
        total = new[layout.STATEMENT_TOTALS[view]]
        for month, cell in total["values"].items():
            if cell.get("applicability") == "not_applicable":
                for line in report["lines"]:
                    assert line["values"][month].get("applicability") == "not_applicable", (
                        prime,
                        view,
                        line["id"],
                        month,
                    )
    income = lines(after["osero", "income"])
    old = lines(before["osero", "income"])
    for key in ("statement.funding", "rewards.lending.sparklend.usds"):
        assert old[key]["values"]["2026-03"]["status"] == "unavailable"
        assert old[key]["total"]["status"] == "partial"
        assert income[key]["values"]["2026-03"]["applicability"] == "not_applicable"
        assert income[key]["total"]["status"] == "available"
    # Cost of capital is Base rate alone for Osero: the year total equals it again.
    assert amount(income["statement.funding"]["total"]) == amount(
        income["funding.sky.net"]["total"]
    )
    balance = lines(after["osero", "balance-sheet"])
    for key in ("equity.of_which.subproxy", "equity.of_which.other"):
        assert balance[key]["values"]["2026-05"]["applicability"] == "not_applicable"
        assert amount(balance[key]["values"]["2026-06"]) is not None


def test_cash_flow_subtotals_follow_the_cash_flow_model():
    from settle.revenue.cash_flow.model import CHILDREN

    for key, ids in CHILDREN.items():
        assert [i for i in layout.CF_CHILDREN[key] if i != layout.INTEREST_OWED] == ids, key
    payables = layout.CF_CHILDREN["payables"]
    assert payables[payables.index("expenses-paid") + 1] == layout.INTEREST_OWED


def test_savings_coverage_requires_matching_accrual(after):
    cash = deepcopy(after["spark", "cash-flow"])
    income = deepcopy(after["spark", "income"])
    lines(income)["funding.savings"]["values"]["2026-09"]["value"] = "1"
    layout.match_savings_coverage(cash, income)
    owed = lines(cash)[layout.INTEREST_OWED]["values"]
    assert owed["2026-10"]["status"] == "available"
    assert owed["2026-09"]["status"] == "partial"
    assert owed["2026-12"]["status"] == "partial"
    assert lines(cash)["other-non-cash"]["values"]["2026-10"]["status"] == "unavailable"


def test_grove_retained_coverage_and_chronicle(after):
    report = after["grove", "income"]
    new = lines(report)
    assert new[layout.NONINTEREST]["values"]["2026-10"]["quality"] == "supported"
    children = [new[r["metric_id"]] for r in report["statement_rows"] if r.get("parent") == "demand"]
    for month in ("2026-10", "2026-11"):
        assert abs(add(*(amount(c["values"][month]) for c in children)) - amount(new["statement.demand"]["values"][month])) <= Decimal("0.01")
SECTION_TOTALS = ("assets.total", "liabilities.total", "equity.total")


def by_section(report):
    """The face lines of each balance-sheet section: the rows directly under it."""
    rows = report["lines"]
    sections = [line["id"] for line in rows if line.get("kind") == "section"]
    face = {}
    for key in sections:
        start = rows.index(next(line for line in rows if line["id"] == key)) + 1
        face[key] = []
        for line in rows[start:]:
            if line.get("kind") in ("section", "total") or line["id"] in SECTION_TOTALS:
                break
            if not line.get("parent") or line.get("parent") == key:
                face[key].append(line["label"])
    return face


COMPACT = ("keel", "skybase")


def test_balance_sheets_follow_the_sheet_rows(after):
    # line_labels.py: Cash, Allocations, Accounts receivable, Non-stable assets, Investments, Other
    # assets; Debt to Sky, User deposits, Accounts payable; equity_layout.py's five face lines.
    assets = [
        "Cash",
        "Allocations",
        "Accounts receivable",
        "Non-stable assets",
        "Investments",
        "Other assets",
    ]
    liabilities = ["Debt to Sky", "User deposits", "Accounts payable"]
    equity = [
        "Contributed capital",
        "Opening balance",
        "Retained earnings",
        "Add back: Prime token expenses",
        "Token buybacks",
    ]
    for prime in ("spark", "grove", "obex", "osero", "keel", "skybase"):
        face = by_section(after[prime, "balance-sheet"])
        present = [label for label in face["assets"]]
        assert present == [label for label in assets if label in present], prime
        assert [x for x in face["liabilities"] if x in liabilities] == [
            x for x in liabilities if x in face["liabilities"]
        ], prime
        if prime in COMPACT:  # only the face lines they hold (owner, 23 Dec 2026)
            assert present == ["Cash", "Accounts receivable", "Other assets"], prime
            assert face["liabilities"] == ["Debt to Sky", "Accounts payable"], prime
            assert face["equity"] == ["Contributed capital", "Retained earnings"], prime
            continue
        assert {"Cash", "Investments", "Other assets"} <= set(present), prime
        assert {"Debt to Sky", "User deposits"} <= set(face["liabilities"]), prime
        assert face["equity"] == equity, prime


def test_shared_balance_sheet_rows_are_shown_when_nil(after):
    for prime in COMPACT:
        assert not any(line.get(layout.ALWAYS) for line in after[prime, "balance-sheet"]["lines"])
    for prime in ("spark", "grove", "obex", "osero"):
        flagged = {
            line["label"]
            for line in after[prime, "balance-sheet"]["lines"]
            if line.get(layout.ALWAYS)
        }
        assert {
            "Investments",
            "User deposits",
            "Contributed capital",
            "Opening balance",
            "Add back: Prime token expenses",
            "Token buybacks",
        } <= flagged, prime


def test_spark_balance_sheet_regroups_within_its_totals(before, after):
    old, new = lines(before["spark", "balance-sheet"]), lines(after["spark", "balance-sheet"])
    report = after["spark", "balance-sheet"]
    for line in report["lines"]:
        # Every subtotal and face total is its rows; the dashboard checks the same perimeter.
        if line["kind"] == "subtotal":
            assert [c["id"] for c in line["components"]] == [
                x["id"] for x in report["lines"] if x.get("parent") == line["id"]
            ], line["id"]
    for key, section in layout.SPARK_TOTALS.items():
        assert [c["id"] for c in new[section]["components"]] == [
            x["id"] for x in report["lines"] if x.get("parent") == key
        ]
    for month in elapsed(report):
        value = lambda k, m=month: amount(new[k]["values"][m])  # noqa: E731
        was = lambda k, m=month: amount(old[k]["values"][m])  # noqa: E731
        # User deposits by token (the Sheet's Savings USDC and Savings USDT): the vaults on every chain.
        for key, parts in (
            ("savings.usdc", ("savings.S56", "savings.S60", "savings.xlayer_usdc")),
            ("savings.usdt", ("savings.S57", "savings.arb_usdt", "savings.xlayer_usdt")),
            ("investments", ("investment.arkis_safe", "other.investment_deposits")),
        ):
            if None not in [was(k) for k in parts]:
                assert value(key) == add(*(was(k) for k in parts)), (key, month)
        # 3F x Steakhouse moves from Morpho to Other assets, the WETH of Savings ETH to Non-stable assets.
        assert same(
            add(value("allocations.morpho"), value("position.steakhouse")),
            was("allocations.morpho"),
        )
        if None not in (was("opening_earnings"), was("current_earnings")):
            assert value("retained_earnings") == add(
                was("opening_earnings"), was("current_earnings")
            )
    nov = lambda k: amount(new[k]["values"]["2026-11"])  # noqa: E731
    assert nov("savings.usdc") == Decimal("268822926.936261") or same(
        nov("savings.usdc"), Decimal("268822926.936261")
    )
    assert nov("investments") == 7000000
    assert new["sky_debt_memo"]["label"] == "Sky direct exposure (not part of the balance sheet)"
    for key in ("equity.of_which.subproxy", "equity.of_which.other"):
        assert new[key]["parent"] == "total_equity"
        assert all(c["status"] == "unavailable" for c in new[key]["values"].values())


def test_the_layout_takes_the_live_builders_current_lines(before):
    """Candidates built since #362 and #377: Grove's launch penalty under its own id,
    and a Spark balance sheet without the staged Galaxy deposit."""
    grove = deepcopy(before["grove", "income"])
    for line in grove["lines"]:
        if line["id"] == "reference.income.L15d":
            line.update(id="expenses.launch_penalty", parent="expenses.other")
    for row in grove["statement_rows"]:
        if row["metric_id"] == "reference.income.L15d":
            row.update(id="expenses.launch_penalty", metric_id="expenses.launch_penalty")
    report = layout.apply("income", "grove", grove)
    rows = {row["id"]: row for row in report["statement_rows"]}
    assert rows["expenses.launch_penalty"]["parent"] == "expenses.other"
    assert rows["expenses.launch_penalty"]["label"] == "Token launch penalty"

    spark = deepcopy(before["spark", "balance-sheet"])
    gone = next(x for x in spark["lines"] if x["id"] == "other.investment_deposits")
    spark["lines"].remove(gone)
    by = lines(spark)
    for line in spark["lines"]:
        if any(c["id"] == gone["id"] for c in line.get("components", [])):
            # The live builder's total never held the deposit.
            line["components"] = [c for c in line["components"] if c["id"] != gone["id"]]
            for month in elapsed(spark):
                line["values"][month] = combine(
                    [(c["id"], c["sign"], by[c["id"]]["values"][month]) for c in line["components"]]
                )
    new = lines(layout.apply("balance-sheet", "spark", spark))
    assert "other.investment_deposits" not in new
    assert [c["id"] for c in new["investments"]["components"]] == ["investment.arkis_safe"]
    assert amount(new["investments"]["values"]["2026-10"]) == 4000000


def test_grove_other_assets_split_into_the_galaxy_deal_and_the_pool(before, after):
    old, new = lines(before["grove", "balance-sheet"]), lines(after["grove", "balance-sheet"])
    sky, pool = new["reference.balance.inv.sky"], new["reference.balance.oa.other"]
    assert (sky["label"], pool["label"]) == ("SKY (Galaxy deal)", "GROVE/USDC pool")
    assert sky["parent"] == "assets.investments" and pool["parent"] == "assets.other"
    for month in elapsed(after["grove", "balance-sheet"]):
        whole = amount(old["reference.balance.oa.other"]["values"][month])
        if whole is None:
            continue
        assert add(amount(sky["values"][month]), amount(pool["values"][month])) == whole
        assert amount(new["assets.investments"]["values"][month]) == add(
            amount(sky["values"][month]), amount(old["reference.balance.oa.eq"]["values"][month])
        )
    # 30 Nov 2026: the 25 + 5,249,975 USDC paid on 28 Nov; the Arrakis USDC leg is the rest.
    assert amount(sky["values"]["2026-11"]) == 5250000
    assert same(amount(pool["values"]["2026-11"]), Decimal("44568.347753"))
    assert amount(sky["values"]["2026-10"]) == 0


def test_compact_balance_sheets_take_the_sheet_face_lines_they_hold(before, after):
    for prime in COMPACT:
        old, new = lines(before[prime, "balance-sheet"]), lines(after[prime, "balance-sheet"])
        report = after[prime, "balance-sheet"]
        for key in (
            "assets.investments",
            "liabilities.deposits",
            "equity.opening",
            "equity.token_awards",
            "equity.buybacks",
        ):
            assert key not in new, (prime, key)
        for key in ("assets.total", "liabilities.total", "equity.total"):
            terms = new[key]["components"]
            for month in elapsed(report):
                total = amount(new[key]["values"][month])
                parts = [amount(new[t["id"]]["values"][month]) for t in terms]
                if total is not None and None not in parts:
                    assert same(total, add(*parts)), (prime, key, month)
                assert total == amount(old[key]["values"][month]), (prime, key, month)
        # Retained earnings is the opening balance plus this year's income, as on the Sheet.
        assert [c["id"] for c in new["equity.retained_earnings"]["components"]] == [
            "equity.retained",
            "equity.current",
        ]


def test_income_shows_the_sheet_shared_rows(after):
    for (prime, view), report in after.items():
        if view != "income":
            continue
        rows = {row["id"]: row for row in report["statement_rows"]}
        new = lines(report)
        # GAR is Skybase's alone (owner, 23 Dec 2026): no nil row on the other primes.
        assert any(r.get("metric_id") == "demand.gar" for r in rows.values()) == (
            prime == "skybase"
        ), prime
        if prime in layout.SHARED_INCOME_EXEMPT:  # Skybase keeps its rows as they were
            assert not any(row.get(layout.ALWAYS) for row in rows.values()), prime
            assert not any(m in new for _, m, _, _ in layout.UNMEASURED), prime
            continue
        for _, metric_id, row_id, _ in layout.UNMEASURED:
            assert rows[row_id]["parent"] == "other-income", prime
            assert rows[row_id].get(layout.ALWAYS), prime
            assert all(
                c["status"] in ("unavailable", "future") for c in new[metric_id]["values"].values()
            ), (prime, metric_id)
            # Not measured: outside Other income, which keeps its figures.
            assert metric_id not in {c["id"] for c in new[layout.OTHER_INCOME]["components"]}
        labels = {row["label"] for row in rows.values() if row.get(layout.ALWAYS)}
        assert {
            "Demand-side revenue",
            "Curator fees",
            "Other income",
            "Incentives and rewards",
            "Gains (losses) on non-stable assets",
            "Total net revenue",
            "Net income",
        } <= labels, prime
        allocation = {"Allocation revenue", "Cost of capital", "Net interest income"}
        if report.get("business_model") == "demand_only":
            assert not allocation & {row["label"] for row in rows.values()}, prime
        else:
            assert allocation <= labels, prime


def test_grove_compensation_and_adjusted_block(after):
    report = after["grove", "income"]
    new = lines(report)
    value = lambda k, m: amount(new[k]["values"][m])  # noqa: E731
    rows = [row["id"] for row in report["statement_rows"]]
    at = rows.index("expenses.compensation")
    assert rows[at + 1 : at + 3] == [
        "expenses.compensation.cash",
        "expenses.compensation.prime_tokens",
    ]
    assert rows[rows.index("adjusted") :] == [
        "adjusted",
        "adjusted.total-expenses",
        "adjusted.less",
        "adjusted.less.compensation",
        "adjusted.less.incentives",
        "adjusted.less.liquidity",
        "adjusted.expenses",
        "adjusted.net-income",
    ]
    # The Sheet's Prime tokens (L12a.2) for August to November 2026, and its Cash (L12a.1).
    for month, tokens, cash in (
        ("2026-08", "311182.86", "594000"),
        ("2026-09", "301144.70", "594000"),
        ("2026-10", "311182.86", "343783"),
        ("2026-11", "301144.70", "343783"),
    ):
        assert value("expenses.compensation.prime_tokens", month) == Decimal(tokens), month
        assert value("expenses.compensation.cash", month) == Decimal(cash), month
    for month in elapsed(report):
        if value("expenses.compensation", month) is None:
            continue
        less = add(
            value("expenses.compensation.prime_tokens", month),
            value("expenses.prime_token", month),
            value("expenses.liquidity", month),
        )
        assert value("adjusted.less", month) == -less, month
        assert value("adjusted.expenses", month) == add(value("expenses.total", month), -less)
        assert value("adjusted.net_income", month) == add(
            value("statement.net_revenue", month), -value("adjusted.expenses", month)
        )


def test_other_income_takes_the_rows_the_build_measures(before, after):
    """From the Sheet of 22 Dec 2026 Spark measures L5b and L5c (D-259, D-284, D-028): they leave
    Noninterest revenue, which the rollup gave them, for Other income."""
    from settle.revenue.financial import metric

    def hundred():
        return {**metric("100", basis="test"), "recognition": "accrual"}

    spark = deepcopy(before["spark", "income"])
    months = elapsed(spark)
    by = lines(spark)
    for _, metric_id, _, _ in layout.UNMEASURED:
        spark["lines"].append(dict(
            id=metric_id, label=metric_id, aggregation="leaf",
            values={m: hundred() for m in months},
        ))
    income = by["statement.noninterest_income"]
    for month in months:
        income["values"][month] = combine(
            [("statement.noninterest_income", 1, income["values"][month])]
            + [(m, 1, hundred()) for _, m, _, _ in layout.UNMEASURED]
        )
    report = layout.apply("income", "spark", spark)
    new, old = lines(report), lines(after["spark", "income"])
    rows = {row["id"]: row for row in report["statement_rows"]}
    extra = 100 * len(layout.UNMEASURED)
    for month in months:
        assert same(amount(new[layout.NONINTEREST]["values"][month]),
                    amount(old[layout.NONINTEREST]["values"][month]))
        assert same(amount(new[layout.OTHER_INCOME]["values"][month]),
                    add(amount(old[layout.OTHER_INCOME]["values"][month]), extra))
    for _, metric_id, row_id, _ in layout.UNMEASURED:
        assert rows[row_id]["parent"] == "other-income"
        assert metric_id in {c["id"] for c in new[layout.OTHER_INCOME]["components"]}
        assert amount(new[metric_id]["values"][months[0]]) == 100
    assert lines(layout.apply("income", "spark", deepcopy(report))) == new


def test_savings_reversal_stays_out_of_depositor_accrual(before):
    from settle.revenue import sheet_other_income as other
    from settle.revenue.cash_flow.model import metric, total

    report = deepcopy(before["spark", "cash-flow"])
    old = lines(report)
    month, kept = next((k, v) for k, v in other.parts("spark", other.INTEREST_IN_POSITIONS).items() if v)
    cells = old["other-non-cash"]["values"]
    accrued = amount(cells[month])
    cells[month] = total([
        ("depositor-interest", 1, cells[month]),
        ("savings-token-interest", -1, metric(kept, refs=["accounting-reference:D-028", other.policy_hash()])),
    ])
    for key in ("non-cash", "net-operating", "net-cash-change"):
        cell = old[key]["values"][month]
        old[key]["values"][month] = metric(add(amount(cell), -kept))
    layout.apply_cash_flow("spark", report)
    assert amount(lines(report)[layout.INTEREST_OWED]["values"][month]) == accrued
    assert amount(cells[month]) == -kept


def test_spark_regrouping_only_allows_last_digit_roundoff(before):
    for delta in ("1e-90", "0.01"):
        report = deepcopy(before["spark", "balance-sheet"])
        cell = lines(report)["total_assets"]["values"]["2026-01"]
        key = "value" if cell.get("value") is not None else "known_value"
        original = amount(cell)
        with localcontext() as ctx:
            ctx.prec = 120
            cell[key] = str(original + Decimal(delta))
        if delta == "0.01":
            with pytest.raises(ValueError, match="total_assets"):
                layout.apply_balance("spark", report)
        else:
            layout.apply_balance("spark", report)
            assert amount(lines(report)["total_assets"]["values"]["2026-01"]) == original


def test_native_grove_total_keeps_the_galaxy_component(before):
    report = deepcopy(before["grove", "balance-sheet"])
    old = lines(report)
    old["assets.total"]["components"] = [{"id": "assets.other", "sign": 1}]
    old["assets.other"]["components"] = [
        {"id": key, "sign": 1} for key in ("reference.balance.oa.eq", "reference.balance.oa.other")
    ]
    layout.apply_balance("grove", report)
    new = lines(report)
    assert [t["id"] for t in new["assets.total"]["components"]] == ["assets.investments", "assets.other"]
    assert [t["id"] for t in new["assets.other"]["components"]] == ["reference.balance.oa.other"]
    assert {t["id"] for t in new["assets.investments"]["components"]} == {
        "reference.balance.oa.eq", "reference.balance.inv.sky"
    }


def test_new_grove_lending_rewards_only_inactive_before_allocation():
    absent = dict(status="unavailable", reason="Entity month/row not published")
    inactive = dict(applicability="not_applicable", reason="Before first allocation")
    rewards = dict(id="rewards.lending.venue.E46", values={
        "a": dict(absent), "b": dict(absent), "c": dict(status="available", value="1")})
    investment = dict(id="investment.venue.E46", values={"a": inactive, "b": {}, "c": inactive})
    assert list(layout._preallocation_rewards({"lines": [investment, rewards]})) == [rewards]
    assert rewards["values"]["a"]["applicability"] == "not_applicable"
    assert rewards["values"]["b"] == absent
    assert rewards["values"]["c"]["value"] == "1"
