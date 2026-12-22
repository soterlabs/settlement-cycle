"""D-052: Spark's own tokens sent to a payee not identified (accounting-reference 505f039).

A payment, booked in Token liquidity and listing costs when sent, at the day's
average price, and credited to Prime token expenses. The amount is the
Sheet's (L15c.2); the transfers behind it are on-chain.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal
from importlib.resources import files


def evidence():
    return json.loads(files(__package__).joinpath("spark_liquidity_tokens.v1.json").read_text())


def apply(snapshot):
    """Add each month's own-token payment to the liquidity leaf and its subtotals."""
    source = evidence()
    rows = {r["id"]: r["values"] for r in snapshot["lines"]}
    sent = {}
    for record in source["records"]:
        month = datetime.fromtimestamp(record["timestamp"], UTC).strftime("%Y-%m")
        sent[month] = sent.get(month, Decimal(0)) + Decimal(record["quantity"])
    if {m: str(q) for m, q in sent.items()} != {
        m: v["quantity"] for m, v in source["months"].items()
    }:
        raise ValueError("D-052 transfers differ from the booked quantities")
    for month, booked in source["months"].items():
        for key in ("expenses.liquidity", "expenses.other", "expenses.total"):
            if rows[key].get(month) is None:
                raise ValueError("D-052 month has no base expense input")
            rows[key][month] = str(Decimal(rows[key][month]) + Decimal(booked["amount_usd"]))
    snapshot["id"] = "spark-expenses-2026.v4"
    snapshot["source"]["liquidity_tokens"] = {
        "input": "spark_liquidity_tokens.v1.json",
        "reference": source["reference"],
        "months": sorted(source["months"]),
    }
    return snapshot
