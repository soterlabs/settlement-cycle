"""Stage the approved statements with the Sheet's decisions of 15 to 22 Dec 2026.

accounting-reference moved from afd038b (12 Dec), the last commit the
settlement cites, to 505f039 (22 Dec). The decisions it records change figures
in the approved Spark and Grove statements. Live candidates take them from the
code in this change; the approved statements, whose 9 Dec inputs the reporting
database no longer holds, take them here, as the October-November
reconciliation did (#377). Each amendment names its decision and source, and
every subtotal it touches is recomputed from its components.

* 4a, Spark's opening equity: the v5 opening policy and payables v2
  (``spark_opening_equity.py``, ``spark_payables.py``).
* 4b, costs and the Base rate: D-291's settlement re-runs left out
  (``sky_rerun_exclusions.py``), D-283's Sky-paid Grove cost
  (``entity/sky_paid_costs.py``), D-052's SPK for liquidity (Spark expenses
  v4) and D-237's Arkis payment as an expense paid.
* 4c, Other income: the Sheet's Unidentified receipts (D-259), Gains
  (losses) on stablecoin swaps (D-284) and Other interest income (D-028,
  D-308), from ``sheet_other_income.py``, and Savings ETH, net in gains every
  month (D-239).
* 4d, Spark allocations: sUSDC and XLayer Morpho revenue (D-056, D-047), the
  Uniswap USDT / USDS fees the settlement did not charge and those not yet
  collected (D-063), USDG (D-302) and sDAI (D-069), from
  ``sheet_allocations.py``.
* 4e, Grove's trading desk and own pool: FalconX's working wallet off the
  cluster (D-306), what the desk holds in Other receivables (D-307) and GROVE
  traded through Grove's own pool in equity (D-305), from
  ``entity/grove-balance-2026.v1.json`` and ``entity/grove-payments.json``.

Run via ``python -m scripts.stage_sheet_december_decisions [--base REF]``.
"""

import argparse
import gzip
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from decimal import localcontext

from scripts.approved_dashboard_release import (
    approved,
    candidates,
    retained_statements,
    write_release,
)
from settle.revenue import statement_layout
from settle.revenue.balance_sheet import combine as combine_stocks
from settle.revenue.cash_flow.model import CHILDREN

SOURCE = (
    "Approved statements with the Sheet's decisions of 15-22 Dec 2026 "
    "(accounting-reference afd038b...505f039)"
)


def by_id(report):
    return {line["id"]: line for line in report["lines"]}


def elapsed(report):
    return [p["key"] for p in report["periods"] if p["state"] != "future"]


def shift(cell, delta, source):
    """Move an amount (and a partial cell's known part) by a sourced delta."""
    cell = deepcopy(cell)
    with localcontext() as ctx:
        ctx.prec = 100
        for key in ("value", "known_value"):
            if cell.get(key) is not None:
                cell[key] = str(D(cell[key]) + D(delta))
    cell["source_paths"] = sorted({*cell.get("source_paths", []), source})
    return cell


def recompute(report, changed, combine):
    """Recompute, from their components, every line that depends on a changed line."""
    lines = by_id(report)
    dependents = set()
    frontier = set(changed)
    while frontier:
        found = {
            line["id"]
            for line in report["lines"]
            if line["id"] not in dependents
            and any(c["id"] in frontier for c in line.get("components") or [])
        }
        dependents |= found
        frontier = found
    months = elapsed(report)
    done = set()

    def evaluate(key):
        if key in done or key not in dependents:
            return
        line = lines[key]
        for c in line["components"]:
            evaluate(c["id"])
        for month in months:
            line["values"][month] = combine(
                [(c["id"], c["sign"], lines[c["id"]]["values"][month]) for c in line["components"]]
            )
        done.add(key)

    for key in sorted(dependents):
        evaluate(key)
    return dependents


def close_totals(report, keys):
    """A balance sheet line's year total is its latest elapsed closing balance."""
    latest = elapsed(report)[-1]
    lines = by_id(report)
    for key in keys:
        lines[key]["total"] = deepcopy(lines[key]["values"][latest])


# 4a. Spark's opening equity: the Sheet's 31 Dec 2025 at 505f039 (D-088, D-101 to D-106, ...).
def spark_opening(report):
    from settle.revenue import spark_opening_equity as opening
    from settle.revenue import spark_payables as payables

    if by_id(report)["opening_earnings"]["values"]["2026-01"]["value"] != opening.V4["opening_earnings"]:
        raise ValueError("Spark's approved balance sheet is not on the v4 opening")
    lines = by_id(report)
    months = elapsed(report)
    awards = str(D(opening.POLICY["token_awards"]) - D(opening.V4["token_awards"]))
    accrual = str(D(payables.POLICY["opening"]) - D(payables.V1["opening"]))
    parent = lines["opening_capital"]
    at = report["lines"].index(parent)
    parts = []
    for key, label in (("operating_wallets", "Operating wallets"), ("allocation_system", "Allocation system")):
        parts.append(
            {
                "id": "opening_capital." + key,
                "label": label,
                "parent": "opening_capital",
                "depth": parent["depth"] + 1,
                "kind": None,
                "components": [],
                "aggregation": "last",
                "values": deepcopy(parent["values"]),
            }
        )
    report["lines"][at + 1 : at + 1] = parts
    lines = by_id(report)
    for month in months:
        refs = parent["values"][month].get("source_refs", [])
        policy = opening.project(month, report["periods"], {}, opening.POLICY)
        for key in ("opening_earnings", "opening_capital.operating_wallets", "opening_capital.allocation_system"):
            cell = policy[key]
            cell.update(recognition="closing_balance", source_refs=refs)
            lines[key]["values"][month] = cell
        lines["token_awards"]["values"][month] = shift(
            lines["token_awards"]["values"][month], awards, opening.POLICY["source"]
        )
        lines["payables"]["values"][month] = shift(
            lines["payables"]["values"][month], accrual, payables.POLICY["source"]
        )
    parent.update(
        kind="subtotal",
        components=[{"id": part["id"], "sign": 1} for part in parts],
    )
    changed = {"opening_earnings", "token_awards", "payables", *(p["id"] for p in parts)}
    touched = recompute(report, changed, combine_stocks)
    close_totals(report, changed | touched)


def move(report, deltas, source, *, aggregation=None):
    """Shift each (line, month) by its delta, and each line's year total by what its months moved.

    A flow's total moves by the sum of its months; a closing balance's (``last``) by its latest
    elapsed month's; an opening (``first``) by its first month's. A cell without an amount stays
    without one.
    """
    lines = by_id(report)
    months = elapsed(report)
    moved = {}
    for (key, month), delta in deltas.items():
        if delta == 0:
            continue
        if month not in months:
            raise ValueError(f"{key} {month}: not an elapsed month")
        lines[key]["values"][month] = shift(lines[key]["values"][month], delta, source)
        moved.setdefault(key, {})[month] = delta
    for key, by_month in moved.items():
        line = lines[key]
        kind = aggregation or line.get("aggregation")
        delta = (
            by_month.get(months[-1], 0) if kind == "last"
            else by_month.get(months[0], 0) if kind == "first"
            else sum(by_month.values(), D(0))
        )
        if line.get("total") is not None and delta:
            line["total"] = shift(line["total"], delta, source)
    return moved


def through(report, start, *keys_and_signs):
    """A closing balance's delta from ``start`` to the last elapsed month, on each signed line.

    A month whose first line has no amount (a partial month not yet closed) is left alone, so its
    subtotals do not move without it.
    """
    return [
        (key, sign, month)
        for month in elapsed(report)
        if month >= start and has_amount(report, keys_and_signs[0][0], month)
        for key, sign in keys_and_signs
    ]


def has_amount(report, key, month):
    cell = by_id(report)[key]["values"][month]
    return cell.get("value") is not None or cell.get("known_value") is not None


def push(deltas, key, month, delta, parents):
    """Carry a delta up every path of signed parents (a sum moves by its parts' signed moves)."""
    deltas[(key, month)] = deltas.get((key, month), D(0)) + delta
    for parent, sign in parents.get(key, ()):
        push(deltas, parent, month, delta * sign, parents)


def component_parents(report):
    parents = {}
    for line in report["lines"]:
        for c in line.get("components") or []:
            parents.setdefault(c["id"], []).append((line["id"], c["sign"]))
    return parents


# 4b. D-291: what September's re-runs of the June and July reports added is left out of the Base rate.
def spark_income(report):
    from settle.revenue import sky_rerun_exclusions as rerun
    from settle.revenue.financial import metric
    from settle.revenue.reporting_expenses import snapshot

    lines = by_id(report)
    if "funding.sky.rerun_after_settlement" in lines:
        raise ValueError("Spark's approved income already leaves the re-runs out")
    excluded = rerun.months("spark")
    funding = lines["funding.sky.net"]
    row = {
        "id": "funding.sky.rerun_after_settlement",
        "label": "Re-run after settlement, left out",
        "aggregation": "leaf",
        "values": {},
    }
    for period in report["periods"]:
        month = period["key"]
        if period["state"] == "future":
            row["values"][month] = {**metric(reason="future_period"), "status": "future"}
        else:
            row["values"][month] = metric(
                excluded.get(month, 0),
                basis="approved_D291_rerun_excluded_by_earning_month",
                source_paths=[rerun.DECISION, rerun.policy_hash()],
            )
    known = [row["values"][m]["value"] for m in elapsed(report)]
    row["total"] = metric(
        sum((D(v) for v in known), D(0)),
        basis="sum_of_selected_monthly_flows",
        source_paths=[rerun.DECISION, rerun.policy_hash()],
    )
    at = max(report["lines"].index(lines[c["id"]]) for c in funding["components"])
    report["lines"].insert(at + 1, row)
    funding["components"].append({"id": row["id"], "sign": 1})
    parents = component_parents(report)
    deltas = {}
    for month, delta in excluded.items():
        push(deltas, "funding.sky.net", month, delta, parents)
    move(report, deltas, rerun.SOURCE)
    # D-052: the dashboard composes Spark's expenses from the shared input; v4 books the June SPK.
    report["shared_expense_input"] = snapshot("spark", 2026)
    if report["shared_expense_input"]["snapshot"]["id"] != "spark-expenses-2026.v4":
        raise ValueError("Spark's expense input is not v4")


CASH_PARENT = {
    child: parent for parent, children in CHILDREN.items() for child in children
} | {"interest-owed-to-users": "payables"}


def cash_delta(report, deltas, key, month, delta):
    """A cash-flow line's move: its subtotals to the net change, and the gap (measured change less
    the statement's), month and running. Opening and closing cash are measured and do not move."""
    while key:
        deltas[(key, month)] = deltas.get((key, month), D(0)) + delta
        key = CASH_PARENT.get(key)
    for key, sign, at in [("reconciliation-gap", -1, month)] + through(
        report, month, ("cumulative-gap", -1)
    ):
        deltas[(key, at)] = deltas.get((key, at), D(0)) + delta * sign


def spark_cash_flow(report):
    from settle.revenue import sky_rerun_exclusions as rerun
    from settle.revenue.spark_liquidity_tokens import evidence

    deltas = {}
    # D-052: booked in net income, added back as an own-token expense; no cash moves.
    for month, booked in evidence()["months"].items():
        cash_delta(report, deltas, "net-income", month, -D(booked["amount_usd"]))
        cash_delta(report, deltas, "token-incentives", month, D(booked["amount_usd"]))
    # D-291: net income rises; nothing is owed, so the gap carries it, as check 1 does.
    for month, delta in rerun.months("spark").items():
        cash_delta(report, deltas, "net-income", month, -delta)
    # D-237: 5,059 USDC the DevCo paid the Arkis SAFE payee on 10 Apr 2026, an expense paid.
    cash_delta(report, deltas, "expenses-paid", "2026-04", D("-5059"))
    move(report, deltas, SHEET)


def spark_balance(report):
    from settle.revenue import sky_rerun_exclusions as rerun
    from settle.revenue.spark_liquidity_tokens import evidence

    parents = component_parents(report)
    deltas = {}
    seeds = [(key, sign, month, D("5059")) for key, sign, month in through(report, "2026-04", ("payables", -1))]  # D-237
    for start, booked in evidence()["months"].items():  # D-052
        for line in (("token_awards", 1), ("current_earnings", -1)):
            seeds += [(*seed, D(booked["amount_usd"])) for seed in through(report, start, line)]
    for start, delta in rerun.months("spark").items():  # D-291
        seeds += [(*seed, delta) for seed in through(report, start, ("current_earnings", -1))]
    for key, sign, month, amount in seeds:
        push(deltas, key, month, amount * sign, parents)
    move(report, deltas, SHEET)


GROVE_EXPENSE = (
    ("expenses.external_services", 1), ("expenses.operating", 1), ("expenses.total", 1),
    ("statement.noninterest_expense", 1), ("adjusted.total_expenses", 1), ("adjusted.expenses", 1),
    ("statement.net_income", -1), ("adjusted.net_income", -1),
)
GROVE_BASE_RATE = (
    ("funding.sky.net", 1), ("statement.cost_of_capital", 1), ("statement.net_interest_income", -1),
    ("statement.net_revenue", -1), ("statement.net_operating_revenue", -1), ("statement.net_income", -1),
    ("adjusted.net_income", -1),
)


def grove_changes():
    from settle.revenue import sky_rerun_exclusions as rerun
    from settle.revenue.entity.sky_paid_costs import COSTS

    costs = [(c["month"], D(c["amount"]), c["settled_month"]) for c in COSTS["grove"]]
    return costs, rerun.months("grove")


def grove_income(report):
    costs, rerun = grove_changes()
    deltas = {}
    for month, amount, _ in costs:  # D-283
        for key, sign in GROVE_EXPENSE:
            deltas[(key, month)] = deltas.get((key, month), D(0)) + amount * sign
    for month, delta in rerun.items():  # D-291
        for key, sign in GROVE_BASE_RATE:
            deltas[(key, month)] = deltas.get((key, month), D(0)) + delta * sign
    move(report, deltas, SHEET)
    grove_income_ties(report)


def grove_income_ties(report):
    lines = by_id(report)

    def v(key, month):
        cell = lines[key]["values"][month]
        return D(cell["value"]) if cell.get("value") is not None else None

    for month in elapsed(report):
        ties = [
            ("statement.net_interest_income", [("statement.investment_income", 1), ("statement.cost_of_capital", -1)]),
            ("statement.net_revenue", [("statement.net_interest_income", 1), ("statement.noninterest_income", 1)]),
            ("statement.net_income", [("statement.net_revenue", 1), ("expenses.total", -1)]),
            ("adjusted.net_income", [("statement.net_income", 1), ("adjusted.less", -1)]),
        ]
        for key, parts in ties:
            values = [v(k, month) for k, _ in parts]
            if v(key, month) is None or any(x is None for x in values):
                continue
            if abs(v(key, month) - sum(x * s for x, (_, s) in zip(values, parts))) > D("0.02"):
                raise ValueError(f"Grove {key} {month} does not tie")


def grove_cash_flow(report):
    costs, rerun = grove_changes()
    deltas = {}
    for month, amount, _ in costs:
        deltas[("net-income", month)] = -amount
    for month, delta in rerun.items():
        deltas[("net-income", month)] = deltas.get(("net-income", month), D(0)) - delta
    move(report, deltas, SHEET)  # the memo only: Grove's direct statement adds no income lines


GROVE_LIABILITY = (
    ("liabilities.other", 1), ("liabilities.payables", 1), ("liabilities.total", 1),
    ("liabilities_equity.total", 1), ("balance-gap", -1),
)
GROVE_EQUITY = (
    ("equity.retained", 1), ("equity.total", 1), ("equity.of_which.other", 1),
    ("liabilities_equity.total", 1), ("balance-gap", -1),
)


def grove_balance(report):
    costs, rerun = grove_changes()
    lines = by_id(report)
    deltas = {}
    for month, amount, settled in costs:
        # D-283: owed to Sky in Other payables until the month the settlement covers.
        for at in elapsed(report):
            if month <= at < settled:
                for key, sign in GROVE_LIABILITY:
                    deltas[(key, at)] = deltas.get((key, at), D(0)) + amount * sign
                cell = lines["liabilities.other"]["values"][at]
                cell["reason"] = (cell.get("reason") or "").rstrip() + (
                    " (3) 34,902 Sky's Demand Side Buffer paid on Grove's behalf on 21 Apr 2026, taken"
                    " back by deduction from MSC #10's payment (June 2026) (D-283)."
                )
        for key, sign, at in through(report, month, *GROVE_EQUITY):
            deltas[(key, at)] = deltas.get((key, at), D(0)) - amount * sign
    for month, delta in rerun.items():
        for key, sign, at in through(report, month, *GROVE_EQUITY):
            deltas[(key, at)] = deltas.get((key, at), D(0)) - delta * sign
    move(report, deltas, SHEET)


def unknown_above(report, ids, reason, *, closing=False):
    """A month where one of ``ids`` has no amount (after the Sheet's last month) leaves every line
    above it known in part: an available cell becomes partial, keeping its amount as the known part."""
    parents = component_parents(report)
    lines = by_id(report)
    above = set()
    frontier = list(ids)
    while frontier:
        for parent, _ in parents.get(frontier.pop(), ()):
            if parent not in above:
                above.add(parent)
                frontier.append(parent)
    months = elapsed(report)
    for month in months:
        if all(has_amount(report, key, month) for key in ids):
            continue
        for key in above:
            cell = lines[key]["values"][month]
            if cell.get("status") == "available":
                cell.update(status="partial", known_value=cell["value"], value=None, reason=reason)
    for key in above:
        line = lines[key]
        if closing:
            line["total"] = deepcopy(line["values"][months[-1]])
        elif line.get("total", {}).get("status") == "available" and any(
            line["values"][m]["status"] != "available" for m in months
        ):
            line["total"].update(status="partial", known_value=line["total"]["value"], value=None,
                                 reason=reason)


# 4c. The Sheet's Other income (``sheet_other_income.py``).
OTHER_INCOME_DECISIONS = {
    "unidentified_receipts": "D-259",
    "stablecoin_swaps": "D-284",
    "other_interest": "D-028",
}


def other_income_cell(amount, decision, recognition):
    from settle.revenue import sheet_other_income as other
    from settle.revenue.financial import metric

    cell = metric(
        amount,
        basis="approved_sheet_other_income_by_month",
        source_paths=["accounting-reference:" + decision, other.policy_hash()],
    )
    cell["recognition"] = recognition
    return cell


def fill(report, line, amounts, decision, recognition):
    """A measured leaf: the Sheet's amount in every elapsed month (nil where it has none)."""
    from settle.revenue import sheet_other_income as other
    from settle.revenue.financial import metric

    months = elapsed(report)
    covered = [m for m in months if m <= other.through()]
    for month in months:
        line["values"][month] = (
            other_income_cell(amounts.get(month, 0), decision, recognition) if month in covered
            else metric(reason=other.BEYOND)
        )
    line["total"] = {
        **other_income_cell(sum((D(amounts.get(m, 0)) for m in covered), D(0)), decision, recognition),
        "basis": "sum_of_selected_monthly_flows",
    }
    if covered != months:  # a month after the Sheet's is unknown: the year is known in part
        line["total"].update(value=None, known_value=line["total"]["value"], status="partial",
                             reason=other.BEYOND)
    if report.get("entity_reporting"):  # entity cells name their quality and month's source
        revisions = {p["key"]: p["revision"] for p in report["periods"]}
        for month in months:
            line["values"][month].update(quality="supported", source_ref=revisions[month])
        line["total"]["quality"] = "supported"
        if "totals_through" in report:  # the year total counts the months through totals_through
            counted = [
                p["key"] for p in report["periods"]
                if p["state"] != "future" and report["totals_through"]
                and p["expected_cutoff"] and p["expected_cutoff"] <= report["totals_through"]
            ]
            if set(counted) <= set(covered):
                value = sum((D(amounts.get(m, 0)) for m in counted), D(0))
                line["total"].update(value=str(value), known_value=None, status="available", reason=None)


def savings_eth(income):
    """D-239: Savings ETH, net is in gains every month. The approved statement's gains.eth_weth left
    out its components in January to September; the delta restores them."""
    lines = by_id(income)
    eth = lines["gains.eth_weth"]
    result = {}
    for month in elapsed(income):
        cells = [lines[c["id"]]["values"][month] for c in eth["components"]] + [eth["values"][month]]
        if any(cell.get("value") is None for cell in cells):  # a month not yet closed
            continue
        parts = sum((D(cell["value"]) * c["sign"] for cell, c in zip(cells, eth["components"])), D(0))
        delta = parts - D(eth["values"][month]["value"])
        if abs(delta) > D("1e-6"):
            result[month] = delta
    if any(not "2026-01" <= month <= "2026-09" for month in result):
        raise ValueError(f"Savings ETH moves outside January to September: {sorted(result)}")
    return result


_SPARK_INCOME = {}


def approved_spark_income():
    """The approved Spark income statement as retained, before any amendment."""
    if not _SPARK_INCOME:
        for meta, body in retained_statements(approved.ROOT, approved.SCOPES):
            if (meta["prime"], meta["view"]) == ("spark", "income"):
                _SPARK_INCOME["report"] = approved.validate_statement(body, meta)
    return _SPARK_INCOME["report"]


def spark_other_income_flows():
    """By month: what Spark's net income gains, and the parts of it that are not cash."""
    from settle.revenue import sheet_other_income as other

    eth = savings_eth(approved_spark_income())
    nonstable = other.parts("spark", other.INTEREST_IN_NONSTABLE)
    positions = other.parts("spark", other.INTEREST_IN_POSITIONS)
    added = [other.months("spark", key) for key in other.LINES]
    months = sorted({m for amounts in [eth, nonstable, positions, *added] for m in amounts})
    return {
        month: {
            # The fee-token interest leaves the reserve gains for Other interest income: no net move.
            "income": sum((a.get(month, D(0)) for a in added), D(0)) + eth.get(month, D(0))
            - nonstable.get(month, D(0)),
            "eth": eth.get(month, D(0)),
            "nonstable": nonstable.get(month, D(0)),
            "positions": positions.get(month, D(0)),
        }
        for month in months
    }


def spark_other_income(report):
    from settle.revenue import sheet_other_income as other

    lines = by_id(report)
    if "revaluation.ops_reserves_interest" in lines:
        raise ValueError("Spark's approved income already holds the Sheet's Other income")
    eth = savings_eth(report)
    deltas = {}
    # D-259, D-284, D-028: in non-interest income (the rollup's unallocated income), shown in Other income.
    for key, (line_id, _, recognition) in other.LINES.items():
        line = lines[line_id]
        if any(cell.get("value") is not None for cell in line["values"].values()):
            raise ValueError(f"{line_id} already has amounts")
        line["unallocated_fee_income"] = True
        amounts = other.months("spark", key)
        fill(report, line, amounts, OTHER_INCOME_DECISIONS[key], recognition)
        for parent, sign in (
            ("statement.noninterest_income", 1),
            ("statement.noninterest_revenue", -1),
            ("statement.other_income", 1),
        ):
            lines[parent]["components"].append({"id": line_id, "sign": sign})
    parents = component_parents(report)
    for key, (line_id, _, _) in other.LINES.items():
        for month, amount in other.months("spark", key).items():
            for parent, sign in parents[line_id]:
                push(deltas, parent, month, amount * sign, parents)
    # D-308: the interest on swept fee tokens over non-stable assets leaves the reserve gains.
    interest = {m: -v for m, v in other.parts("spark", other.INTEREST_IN_NONSTABLE).items()}
    reserves = lines["revaluation.ops_reserves"]
    moved = {
        "id": "revaluation.ops_reserves_interest",
        "label": "Interest on swept fee tokens, in Other interest income",
        "aggregation": "leaf",
        "values": deepcopy(reserves["values"]),
    }
    fill(report, moved, interest, "D-308", "accrual")
    report["lines"].insert(report["lines"].index(reserves) + 1, moved)
    lines["gains.other_reserves"]["components"].append({"id": moved["id"], "sign": 1})
    parents = component_parents(report)
    for month, amount in interest.items():
        push(deltas, "gains.other_reserves", month, amount, parents)
    # D-239: Savings ETH, net, in gains every month.
    for month, delta in eth.items():
        push(deltas, "gains.eth_weth", month, delta, parents)
    move(report, deltas, SHEET)
    unknown_above(report, [*(line_id for line_id, _, _ in other.LINES.values()), moved["id"]], other.BEYOND)


def spark_cash_flow_other_income(report):
    deltas = {}
    for month, flow in spark_other_income_flows().items():
        cash_delta(report, deltas, "net-income", month, flow["income"])
        # Non-stable gains reverse statement.gains: Savings ETH comes in, the fee-token interest goes out.
        cash_delta(report, deltas, "non-stable-gains", month, -(flow["eth"] - flow["nonstable"]))
        # Fee-token interest is received in kind (D-308); savings-token interest stays in positions (D-028).
        cash_delta(report, deltas, "non-stable-transfers", month, -flow["nonstable"])
        cash_delta(report, deltas, "other-non-cash", month, -flow["positions"])
    # D-259: November's 90,000 from Coinbase Prime is an unidentified receipt, not funds from off-chain.
    cash_delta(report, deltas, "funds-from-offchain", "2026-11", D("-90000"))
    move(report, deltas, SHEET)
    # Other non-cash has no retained amount: the interest reversal is its known part, as live.
    from settle.revenue import sheet_other_income as other
    from settle.revenue.cash_flow.model import metric as cash_metric
    from settle.revenue.cash_flow.model import total as cash_total

    line = by_id(report)["other-non-cash"]
    refs = ["accounting-reference:D-028", other.policy_hash()]
    revisions = {p["key"]: p["revision"] for p in report["periods"]}
    for month, flow in spark_other_income_flows().items():
        if not flow["positions"]:
            continue
        line["values"][month] = cash_total([
            ("retained", 1, line["values"][month]),
            ("savings-token-interest", -1, cash_metric(
                flow["positions"], recognition="accrual", quality="estimate", refs=refs)),
        ], reason=line["values"][month].get("reason") or "Missing cash-flow inputs")
        line["values"][month]["source_ref"] = revisions[month]
    line["total"] = cash_total([(m, 1, line["values"][m]) for m in elapsed(report)])


def spark_balance_other_income(report):
    parents = component_parents(report)
    deltas = {}
    seeds = []
    for start, flow in spark_other_income_flows().items():
        seeds += [(*seed, flow["income"]) for seed in through(report, start, ("current_earnings", 1))]
    seeds += [(*seed, D("90000")) for seed in through(report, "2026-11", ("funds_from_offchain", -1))]
    for key, sign, month, amount in seeds:
        push(deltas, key, month, amount * sign, parents)
    move(report, deltas, SHEET)


GROVE_RECEIPTS = (
    ("statement.noninterest_income", 1), ("statement.other_income", 1), ("statement.net_revenue", 1),
    ("statement.net_income", 1), ("adjusted.net_income", 1),
)


def grove_receipts():
    from settle.revenue import sheet_other_income as other

    return other.months("grove", "unidentified_receipts")


def grove_other_income(report):
    from settle.revenue import sheet_other_income as other

    lines = by_id(report)
    line_id, _, recognition = other.LINES["unidentified_receipts"]
    line = lines[line_id]
    if any(cell.get("value") is not None for cell in line["values"].values()):
        raise ValueError(f"Grove's {line_id} already has amounts")
    fill(report, line, grove_receipts(), "D-259", recognition)
    lines["statement.noninterest_revenue"]["components"].append({"id": line_id, "sign": -1})
    lines["statement.other_income"]["components"].append({"id": line_id, "sign": 1})
    deltas = {}
    for month, amount in grove_receipts().items():
        for key, sign in GROVE_RECEIPTS:
            deltas[(key, month)] = deltas.get((key, month), D(0)) + amount * sign
    move(report, deltas, SHEET)
    lines = by_id(report)
    for month in elapsed(report):  # Grove's subtotals have no components: walk its chain by hand
        if not has_amount(report, line_id, month):
            for key, _ in GROVE_RECEIPTS + (("statement.noninterest_revenue", 1),):
                cell = lines[key]["values"][month]
                if cell.get("status") == "available":
                    cell.update(status="partial", known_value=cell["value"], value=None, reason=other.BEYOND)
    grove_income_ties(report)


def grove_cash_flow_other_income(report):
    move(report, {("net-income", m): a for m, a in grove_receipts().items()}, SHEET)


def grove_balance_other_income(report):
    deltas = {}
    for month, amount in grove_receipts().items():
        for key, sign, at in through(report, month, *GROVE_EQUITY):
            deltas[(key, at)] = deltas.get((key, at), D(0)) + amount * sign
    move(report, deltas, SHEET)


# 4d. The Sheet's Spark allocations (``sheet_allocations.py``).
INCOME_FAMILIES = {
    "Other reviewed vaults": "statement.family.other_reviewed_vaults",
    "Morpho vaults": "statement.family.morpho_vaults",
    "Uniswap v4": "statement.family.uniswap_v4",
}


def allocation_income():
    """By month: the Allocation revenue the Sheet adds."""
    from settle.revenue import sheet_allocations as sheet

    result = {}
    for spec in sheet.income().values():
        for month, amount in sheet.months(spec).items():
            result[month] = result.get(month, D(0)) + amount
    return result


def spark_allocation_income(report):
    from settle.revenue import sheet_allocations as sheet
    from settle.revenue.financial import metric
    from settle.revenue.financial_spark_review import sheet_allocation_rows

    lines = by_id(report)
    deltas = {}
    for spec in sheet.income().values():
        if spec["line"] in lines:
            raise ValueError(f"Spark's approved income already holds {spec['line']}")
        amounts = sheet.months(spec)
        row = {"id": spec["line"], "label": spec["label"], "family": spec["family"],
               "aggregation": "leaf", "values": {}}
        for period in report["periods"]:
            month = period["key"]
            if period["state"] == "future":
                row["values"][month] = {**metric(reason="future_period"), "status": "future"}
            elif month > sheet.through():
                row["values"][month] = metric(reason=sheet.BEYOND)
            else:
                row["values"][month] = metric(amounts.get(month, 0), basis=sheet.BASIS, source_paths=[
                    "accounting-reference:" + spec["decision"], sheet.policy_hash()])
        months = elapsed(report)
        row["total"] = metric(sum((amounts.get(m, D(0)) for m in months), D(0)),
                              basis="sum_of_selected_monthly_flows",
                              source_paths=["accounting-reference:" + spec["decision"], sheet.policy_hash()])
        if months[-1] > sheet.through():
            row["total"].update(value=None, known_value=row["total"]["value"], status="partial",
                                reason=sheet.BEYOND)
        family = lines[INCOME_FAMILIES[spec["family"]]]
        at = max(report["lines"].index(lines[c["id"]]) for c in family["components"])
        report["lines"].insert(at + 1, row)
        for parent in (family, lines["statement.interest"]):
            parent["components"].append({"id": row["id"], "sign": 1})
        parents = component_parents(report)
        for month, amount in amounts.items():
            for parent, sign in parents[row["id"]]:
                push(deltas, parent, month, amount * sign, parents)
        lines = by_id(report)
    move(report, deltas, SHEET)
    unknown_above(report, [spec["line"] for spec in sheet.income().values()], sheet.BEYOND)
    sheet_allocation_rows(report, report["statement_rows"])


def spark_cash_flow_allocations(report):
    deltas = {}
    for month, amount in allocation_income().items():
        # Revenue kept in the positions: no cash moves.
        cash_delta(report, deltas, "net-income", month, amount)
        cash_delta(report, deltas, "allocation-yield-kept", month, -amount)
    move(report, deltas, SHEET)


def spark_balance_allocations(report):
    from settle.revenue import sheet_allocations as sheet

    lines = by_id(report)
    months = elapsed(report)
    seeds = []
    for key in ("xlayer_morpho", "usdg", "sdai"):
        spec = sheet.balance()[key]
        if spec["line"] in lines:
            raise ValueError(f"Spark's approved balance sheet already holds {spec['line']}")
        amounts = sheet.months(spec)
        parent = lines[spec["parent"]]
        row = {"id": spec["line"], "label": spec["label"], "parent": parent["id"],
               "depth": parent["depth"] + 1, "kind": None, "components": [], "aggregation": "last",
               "values": {}}
        for period in report["periods"]:
            month = period["key"]
            ref = period["sources"].get("stocks") or period["sources"].get("cash")
            row["values"][month] = (
                {**deepcopy(parent["values"][month]), "status": "future"} if period["state"] == "future"
                else balance_cell(spec, amounts.get(month, D(0)) if month <= sheet.through() else None, ref)
            )
        row["total"] = deepcopy(row["values"][months[-1]])
        siblings = [c["id"] for c in parent["components"]]
        at = max(report["lines"].index(lines[s]) for s in siblings) + 1 if siblings else (
            report["lines"].index(parent) + 1)
        report["lines"].insert(at, row)
        parent["components"].append({"id": row["id"], "sign": 1})
        lines = by_id(report)
        seeds += [(parent["id"], month, amount) for month, amount in amounts.items() if month in months]
    # D-063: the fees earned and not collected return to the USDT / USDS position.
    for month, fees in sheet.months(sheet.balance()["uniswap_fees"]).items():
        seeds.append(("position.S62", month, fees))
    # Allocation revenue raises this year's earnings from its month on.
    for start, amount in allocation_income().items():
        seeds += [(key, month, amount) for key, _, month in through(report, start, ("current_earnings", 1))]
    parents = component_parents(report)
    deltas = {}
    for key, month, amount in seeds:
        push(deltas, key, month, amount, parents)
    move(report, deltas, SHEET)
    unknown_above(report, [sheet.balance()[k]["line"] for k in ("xlayer_morpho", "usdg", "sdai")],
                  sheet.BEYOND, closing=True)


def balance_cell(spec, value, ref):
    from settle.revenue import sheet_allocations as sheet
    from settle.revenue.balance_sheet import stock

    if not ref:
        return stock(reason="Selected closing stock publication is unavailable")
    if value is None:
        return stock(reason=sheet.BEYOND)
    cell = stock(value, ref=ref)
    cell.update(basis=sheet.BASIS, source_paths=[
        "accounting-reference:" + spec["decision"], sheet.policy_hash()])
    return cell


# 4e. Grove: FalconX's working wallet off the cluster (D-306), what the desk holds in Other
# receivables (D-307), GROVE traded through Grove's own pool in equity (D-305).
FALCONX = "0x94b398acb2fce988871218221ea6a4a2b26cccbc"
# FalconX's cash at 31 Dec 2025 (USDC 5,849.73 and USDT 118,729.72 on Ethereum, USDC 207,788.13 on
# Monad), the old Sheet's reads, in Grove's approved January opening cash.
FALCONX_DECEMBER = (
    D("332367.584538"),
    "https://github.com/soterlabs/accounting-reference/blob/0fa4450dfabfe816147c463e9105f7be079f7765"
    "/Build/raw/grove/2025-12/bs_reads.json#wallets",
)
# October's native statement: FalconX's six payments out (now not Grove's cash paid), and the pool
# earnings it swept in from the Uniswap position (2,990.05, an allocation change) and from a mint
# (7,077.81, unclassified). See grove-payments.json and the October entity month.
FALCONX_OCTOBER = dict(paid=D("218382.272063"), allocation=D("2990.049048"), unclassified=D("7077.807963"))
_GROVE_BALANCE = {}


def approved_grove_balance():
    """The approved Grove balance sheet as retained, before any amendment."""
    if not _GROVE_BALANCE:
        for meta, body in retained_statements(approved.ROOT, approved.SCOPES):
            if (meta["prime"], meta["view"]) == ("grove", "balance-sheet"):
                _GROVE_BALANCE["report"] = approved.validate_statement(body, meta)
    return _GROVE_BALANCE["report"]


def falconx_cash():
    """FalconX's cash in Grove's approved Other cluster wallets, by month end (Jan-Sep 2026)."""
    line = by_id(approved_grove_balance())["reference.balance.cash.4"]
    if line["label"] != "Other cluster wallets":
        raise ValueError("Grove's cash group 4 is not Other cluster wallets")
    cash = {
        month: D(cell["value"])
        for month, cell in line["values"].items()
        if cell.get("value") is not None and D(cell["value"])
    }
    if sorted(cash) != [f"2026-{m:02d}" for m in range(1, 10)]:
        raise ValueError("FalconX's cash is not Grove's whole Other cluster wallets, Jan-Sep")
    return cash


def desk():
    """What FalconX holds for Grove at each month end, from the reviewed schedule (D-307)."""
    from settle.revenue.entity.grove_balance import schedule

    plan = schedule()["desk"]
    if plan["wallet"] != FALCONX:
        raise ValueError("The desk schedule names another wallet")
    held = {}
    for month in (f"2026-{m:02d}" for m in range(1, 12)):
        items = [
            i for i in plan["items"]
            if i["from"] <= month and (not i.get("until") or month < i["until"])
        ]
        if items:
            held[month] = sum((D(i["amount"]) for i in items), D(0))
    return held


def own_pool(report):
    """Grove's share of its own pool's USDC less the 20,000 it put in, from Other assets (D-305)."""
    from settle.revenue.entity.grove_balance import schedule

    pool = schedule()["arrakis"]["own_pool"]
    line = by_id(report)["reference.balance.oa.other"]
    if line["label"] != "GROVE/USDC pool":
        raise ValueError("Grove's Other assets row is not the GROVE/USDC pool")
    return {
        month: D(line["values"][month]["value"]) - D(pool["put_in"])
        for month in elapsed(report)
        if month >= pool["since"] and line["values"][month].get("value") is not None
    }


GROVE_ASSET = (("assets.total", 1), ("balance-gap", 1))
GROVE_PAYABLE = (
    ("liabilities.payables", 1), ("liabilities.total", 1), ("liabilities_equity.total", 1),
    ("balance-gap", -1),
)
GROVE_BUYBACKS = (
    ("equity.buybacks", 1), ("equity.total", 1), ("equity.of_which.other", 1),
    ("liabilities_equity.total", 1), ("balance-gap", -1),
)
DESK_NOTE = (
    " Held at FalconX (D-307): what the desk holds for Grove and is seen on-chain, not re-priced,"
    " until it comes back or is expensed: position cash idle in its wallet (2,254.27, January 2026),"
    " the MON reward on the Monad position (12,380.84, from February 2026), pool earnings swept"
    " (10,067.86, from October 2026) and the 100,000 sent on 13 Nov 2026 to buy GROVE."
)
POOL_NOTE = (
    "GROVE traded through Grove's own pool is equity, not income (D-305): the pool's USDC at month"
    " end (Other assets, GROVE/USDC pool) less the 20,000 Grove put in, August 2026."
)


def grove_balance_desk(report):
    lines = by_id(report)
    if "equity.buybacks.own_pool" in lines:
        raise ValueError("Grove's balance sheet already has the own pool row")
    deltas = {}

    def add(key, month, amount, chain):
        for line, sign in ((key, 1), *chain):
            deltas[(line, month)] = deltas.get((line, month), D(0)) + amount * sign

    for month, amount in falconx_cash().items():  # D-306
        add("reference.balance.cash.4", month, -amount, (("assets.cash", 1), *GROVE_ASSET))
    for month, amount in desk().items():  # D-307
        add("reference.balance.ar.other", month, amount, (("assets.receivables", 1), *GROVE_ASSET))
    paid = FALCONX_OCTOBER["paid"]
    for month, amount in (("2026-10", paid), ("2026-11", paid + D(100000))):  # D-306, D-307
        add("reference.balance.ap.exp", month, amount, GROVE_PAYABLE)
    pool = own_pool(report)
    for month, amount in pool.items():  # D-305
        add("equity.buybacks", month, amount, GROVE_BUYBACKS[1:])
    move(report, deltas, SHEET)
    for month in desk():
        cell = lines["reference.balance.ar.other"]["values"][month]
        if cell.get("basis") == "reviewed_nil_balance":
            cell["basis"] = "reviewed_desk_receivable"
        cell["reason"] = ((cell.get("reason") or "").rstrip() + DESK_NOTE).strip()
    parent = lines["equity.buybacks"]
    row = {
        "id": "equity.buybacks.own_pool",
        "kind": None,
        "check": False,
        "depth": parent["depth"] + 1,
        "label": "Traded through Grove's own pool, net",
        "parent": "equity.buybacks",
        "aggregation": "last",
        "values": deepcopy(parent["values"]),
        "total": deepcopy(parent["total"]),
    }
    for month in pool:
        row["values"][month].update(basis="own_pool_usdc_less_put_in", reason=POOL_NOTE)
    report["lines"].insert(report["lines"].index(parent) + 1, row)


def grove_cash_flow_desk(report):
    cash = falconx_cash()
    before, source = FALCONX_DECEMBER
    deltas = {}

    def add(key, month, amount):
        deltas[(key, month)] = deltas.get((key, month), D(0)) + amount

    for month in [f"2026-{m:02d}" for m in range(1, 11)]:  # D-306: FalconX's cash is not Grove's
        after = cash.get(month, D(0))
        for key, amount in (
            ("opening-cash", -before), ("closing-cash", -before), ("measured-cash", -after),
            ("measured-change", before - after), ("reconciliation-gap", before - after),
        ):
            add(key, month, amount)
        if month in cash:  # the reference months show their gap as unclassified movements
            add("unclassified-net", month, before - after)
        before = after
    october = FALCONX_OCTOBER  # D-306: what FalconX paid out and took in is not Grove's cash
    net = october["paid"] - october["allocation"]
    for key, amount in (
        ("expenses-paid", october["paid"]), ("net-operating", october["paid"]),
        ("allocation-changes", -october["allocation"]), ("net-investing", -october["allocation"]),
        ("net-cash-change", net), ("closing-cash", net), ("reconciliation-gap", -net),
        ("unclassified-net", -october["unclassified"]),
    ):
        add(key, "2026-10", amount)
    for key, amount in (  # D-307: the 100,000 sent to buy GROVE is held at the desk (row 22)
        ("expenses-paid", D(100000)), ("net-operating", D(100000)),
        ("investments", D(-100000)), ("net-investing", D(-100000)),
    ):
        add(key, "2026-11", amount)
    move(report, deltas, SHEET)
    cell = by_id(report)["opening-cash"]["values"]["2026-01"]
    cell["source_paths"] = sorted({*cell["source_paths"], source})


SHEET = "https://github.com/soterlabs/accounting-reference/blob/505f039/Decisions.md"

AMENDMENTS = {
    ("spark", "balance-sheet"): [
        spark_opening, spark_balance, spark_balance_other_income, spark_balance_allocations,
    ],
    ("spark", "income"): [spark_income, spark_other_income, spark_allocation_income],
    ("spark", "cash-flow"): [spark_cash_flow, spark_cash_flow_other_income, spark_cash_flow_allocations],
    ("grove", "income"): [grove_income, grove_other_income],
    ("grove", "cash-flow"): [grove_cash_flow, grove_cash_flow_other_income, grove_cash_flow_desk],
    ("grove", "balance-sheet"): [grove_balance, grove_balance_other_income, grove_balance_desk],
}


def amended(entry):
    meta, body = entry
    steps = AMENDMENTS.get((meta["prime"], meta["view"]))
    if not steps:
        return entry
    report = approved.validate_statement(body, meta)
    with localcontext() as ctx:  # the dashboard checks every subtotal exactly, to 100 digits
        ctx.prec = 100
        for step in steps:
            step(report)
    statement_layout.rehash(report)
    revision, compressed = candidates.project(
        report, meta["prime"], meta["year"], meta["view"], date.fromisoformat(meta["as_of"])
    )
    return {**meta, "revision": revision}, gzip.decompress(compressed)


def stage(base):
    root = approved.ROOT
    entries = [amended(entry) for entry in retained_statements(root, approved.SCOPES)]
    entries.sort(key=lambda entry: (entry[0]["prime"], entry[0]["view"]))
    write_release(root, entries, SOURCE, base)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    stage(args.base)


if __name__ == "__main__":
    main()
