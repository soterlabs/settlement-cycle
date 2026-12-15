"""Audit the immutable review baseline independently of future releases."""

import csv
import json
from decimal import Decimal
from pathlib import Path


def test_spark_external_receipts_bridge():
    root = Path(__file__).resolve().parents[2]
    base = root / "reconciliation/spark-2026"
    statement = "505574fe76a3ee2c0e6c71112aa4bdba1c3a4a12a584e182db39ea7ced43e8da"
    report = json.loads(
        (root / "reporting-publications/statements" / f"{statement}.json").read_bytes()
    )["report"]
    line = next(r for r in report["lines"] if r["id"] == "external-receipts")
    with (base / "external-receipt-ledgers.csv").open() as f:
        entries = list(csv.DictReader(f))
    with (base / "receipts.csv").open() as f:
        for period, row in zip(report["periods"][:9], csv.DictReader(f), strict=True):
            month = period["key"]
            assert (month, period["revision"]) == (row["period"], row["revision"])
            legs = [e for e in entries if e["period"] == month]
            assert {e["revision"] for e in legs} == {row["revision"]}
            assert sum(int(e["events"]) for e in legs) == int(row["legs"])
            amounts = {e["category"]: Decimal(e["amount"]) for e in legs}
            assert sum(amounts.values()) == Decimal(row["gross"])
            for source, column in (
                ("loan", "loan_in_bridge"),
                ("maple", "Maple_in_bridge"),
                ("LSSKY", "staking"),
                ("ERC4626", "ERC4626"),
                ("Steakhouse", "Steakhouse"),
            ):
                assert amounts.get(source, 0) == Decimal(row[column])
            net = (
                Decimal(row["gross"])
                - Decimal(row["loan_in_bridge"])
                - Decimal(row["Maple_in_bridge"])
            )
            cell = line["values"][month]
            assert net == Decimal(row["published"]) == Decimal(cell["value"] or cell["known_value"])
