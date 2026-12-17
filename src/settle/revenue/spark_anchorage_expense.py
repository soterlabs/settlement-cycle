"""Reporting-only assumption for the March escrow payment, pending an invoice."""

from copy import deepcopy
from decimal import Decimal

MONTH = "2026-03"
COST = Decimal("133500")
REASON = (
    "Provisional Anchorage venue expense at payment, assumed additional to the "
    "workbook provision. Confirm purpose and overlap before replacing with actuals."
)
PAYMENT = {
    "chain": "ethereum",
    "tx_hash": "0x2792f335102a746fa1b65907454b03c0e7cedb6242e7cc607ed0432345b8110a",
    "log_index": 167,
    "block": 24750704,
    "timestamp": 1774636331,
    "token": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
    "from": "0x1601843c5e9bc251a3272907010afa41fa18347e",
    "to": "0x49506c3aa028693458d6ee816b2ec28522946872",
    "amount_usd": str(-COST),
    "parts": [
        dict(line_id="expenses-paid", amount_usd=str(-COST), quality="estimate", reason=REASON)
    ],
}


def apply(snapshot):
    rows = {r["id"]: r["values"] for r in snapshot["lines"]}
    if (
        snapshot["id"] != "spark-expenses-2026.v3"
        or Decimal(rows["expenses.custody"][MONTH]) != 100000
    ):
        raise ValueError("Recheck Anchorage overlap with the March expense input")
    for key in ("expenses.custody", "expenses.other", "expenses.total"):
        rows[key][MONTH] = str(Decimal(rows[key][MONTH]) + COST)
    snapshot["id"] = "spark-expenses-2026.v4"
    snapshot["source"]["anchorage_expense"] = {
        "months": [MONTH],
        "methodology": REASON,
        "payment": deepcopy(PAYMENT),
    }
