from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from settle.revenue.cash_flow.config import load
from settle.revenue.cash_flow.spark_payees import (
    SAFE,
    SUSDS,
    SWAP,
    USDC,
    classify,
    reviewed_payees,
)


def test_d168_mapped_cash_only_and_unique_payments():
    wallets = load()["wallets"]["ethereum"]
    index = reviewed_payees()
    totals = Counter()
    for (tx, log), row in index.items():
        args = (SUSDS, row["sender"], row["to"], int(row["shares"]), wallets)
        line, amount, _ = classify(index, tx, log, *args)
        assert line == "expenses-paid"
        totals[datetime.fromtimestamp(row["timestamp"], UTC).month] += amount
        with pytest.raises(ValueError):
            classify(index, tx, log, USDC, *args[1:])
        assert classify(index, tx, -1, *args) is None
    assert len(index) == 89
    assert {m: round(v, 2) for m, v in totals.items()} == dict(
        enumerate(
            map(
                Decimal,
                ["-514658.64", "-130042.50", "-611039.25", "-408312.04", "-716340", "-107742.10"],
            ),
            1,
        )
    )
    line, value, _ = classify(
        index,
        SWAP,
        773,
        USDC,
        SAFE,
        "0xd0a61f2963622e992e6534bde4d52fd0a89f39e0",
        72018830000,
        wallets,
    )
    assert line == "internal-routing" and value == Decimal("-72018.83")


def test_owned_susds_mints_are_cash_conversions():
    from settle.revenue.cash_flow.spark_payees import conversion, operating_mints

    records = operating_mints()
    assert len(records) == 6
    assert sum(int(x["raw"]) for x in records.values()) == Decimal("2592600.97") * 10**18
    for r in records.values():
        token = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
        assert str(r["mint"]) in conversion(r, token, r["sender"], SUSDS, int(r["raw"]))
        with pytest.raises(ValueError):
            conversion(r, token, r["sender"], SUSDS, 1)
