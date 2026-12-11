"""Reviewed Anchorage splits for reporting, independent of MSC's cash policy."""

from datetime import UTC, datetime
from decimal import Decimal
import json
from importlib.resources import files

from .anchorage_principal import policy as principal_policy


def records():
    path = files(__package__).joinpath("spark_anchorage_receipt_interest.v1.json")
    rows = json.loads(path.read_text())["remittances"]
    sources = {r["tx_hash"]: r for r in principal_policy()["events"]}
    for item in rows:
        row = item["record"]
        deliveries = [sources[tx] for tx in item["loan_tx_hashes"]]
        gross = sum(Decimal(e["units"]) for e in deliveries) / 10**6
        principal = sum(Decimal(e["principal_units"]) for e in deliveries) / 10**6
        portions = {p["line_id"]: Decimal(p["amount_usd"]) for p in row["parts"]}
        if (
            any(e["recipient"] != row["from"] or e["block"] >= row["block"] for e in deliveries)
            or gross != Decimal(row["amount_usd"])
            or principal != portions.get("allocation-changes", Decimal(0))
            or gross - principal != portions["external-receipts"]
        ):
            raise ValueError("Reviewed Anchorage remittance differs from the loan split")
    return [item["record"] for item in rows]


def monthly(cutoff):
    for row in records():
        paid = datetime.fromtimestamp(row["timestamp"], UTC).date().isoformat()
        if paid[:7] == cutoff[:7] and paid <= cutoff:
            interest = row["parts"][-1]
            return dict(
                status="available", quality="supported", value=interest["amount_usd"],
                basis=interest["reason"],
                source_paths=[f"{row['chain']}:{row['tx_hash']}:{row['log_index']}"],
            )
    return None
