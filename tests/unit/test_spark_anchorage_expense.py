from decimal import Decimal

import pytest

from settle.revenue.cash_flow.classify import collect_ledger
from settle.revenue.cash_flow.collector import TRANSFER
from settle.revenue.cash_flow.config import load
from settle.revenue.reporting_expenses import snapshot
from settle.revenue.spark_anchorage_expense import COST, MONTH, PAYMENT, apply


def test_only_exact_reviewed_escrow_event_changes_category():
    event = {k: PAYMENT[k] for k in ("chain", "block", "tx_hash", "timestamp", "log_index")}
    event.update(
        address=PAYMENT["token"],
        topic0=TRANSFER,
        topic1="0x" + PAYMENT["from"][2:].zfill(64),
        topic2="0x" + PAYMENT["to"][2:].zfill(64),
        topic3=None,
        data=f"0x{133500000000:064x}",
    )

    def entry(review=True, **changes):
        rows = collect_ledger(
            {"chains": {"ethereum": {"events": [dict(event, **changes)]}}},
            config=load(review=review),
        )["entries"]
        assert len(rows) == 1
        return rows[0]

    row = entry()
    assert row["line_id"] == "expenses-paid" and row["quality"] == "estimate"
    assert Decimal(row["amount_usd"]) == -COST
    assert entry(log_index=168)["line_id"] == "allocation-changes"
    assert entry(data=f"0x{133500000001:064x}")["line_id"] == "allocation-changes"
    assert entry(False)["line_id"] == "allocation-changes"


def test_legacy_revision_and_single_march_charge():
    before = snapshot(
        "spark", 2026, "b992e11693a56a7ffee7a5afa4af1234cccc14a52c9f7e283e251f1aabdd14a9"
    )["snapshot"]
    after = snapshot("spark", 2026)["snapshot"]
    for a, b in zip(before["lines"], after["lines"], strict=True):
        expected = a["values"].copy()
        if a["id"] in ("expenses.custody", "expenses.other", "expenses.total"):
            expected[MONTH] = str(Decimal(expected[MONTH]) + COST)
        assert b["values"] == expected
    with pytest.raises(ValueError, match="overlap"):
        apply(after)
