"""Restage the March Spark expense and reclassify the existing cash payment once."""

from copy import deepcopy

from scripts.stage_spark_autumn_yield import shift
from scripts.stage_spark_partner import resum, stage
from settle.revenue.reporting_expenses import snapshot
from settle.revenue.spark_anchorage_expense import COST, MONTH, PAYMENT
from settle.revenue.verification import digest

BASE = "7dfc57908bf4cf5eba86e098b888b6cb0827c3520f7f75f1e3782c9b76dc9af0"
PREVIOUS = "b992e11693a56a7ffee7a5afa4af1234cccc14a52c9f7e283e251f1aabdd14a9"


def amend(income, cash, balance):
    if income["shared_expense_input"] != snapshot("spark", 2026, PREVIOUS):
        raise ValueError("Check prior Spark expense revision")
    # Dashboard composes expenses and net income from the selected input.
    selected = snapshot("spark", 2026)
    if selected["snapshot"]["source"]["anchorage_expense"]["payment"] != PAYMENT:
        raise ValueError("Unexpected expense source")
    income["shared_expense_input"] = selected
    rows = {r["id"]: r for r in cash["lines"]}
    changes = {
        "expenses-booked": COST,
        "expenses-paid": -COST,
        "net-income": -COST,
        "net-operating": -COST,
        "allocation-changes": COST,
        "gross-allocation-cash": COST,
        "net-investing": COST,
    }
    ref = digest(PAYMENT)
    for k, delta in changes.items():
        cell = rows[k]["values"][MONTH]
        shift(cell, delta, ref)
        if k in ("expenses-booked", "net-income"):
            cell["source_paths"].append("expense:" + selected["revision_id"])
        if k in ("expenses-paid", "allocation-changes"):
            cell["event_count"] += 1 if k == "expenses-paid" else -1
    resum(rows, changes)
    for row in balance["lines"]:
        if row["id"] in {"current_earnings", "total_equity", "liabilities_equity"}:
            for month, cell in row["values"].items():
                if month >= MONTH:
                    shift(cell, -COST, ref)
                    cell["quality"] = "estimate"
            row["total"] = deepcopy(row["values"][max(row["values"])])


if __name__ == "__main__":
    stage(
        BASE,
        ["income", "cash-flow", "balance-sheet"],
        amend,
        "Spark March Anchorage escrow payment as provisional venue expense",
    )
