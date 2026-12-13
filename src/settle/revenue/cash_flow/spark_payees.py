"""Reviewed D-168 sUSDS outflows from measured operating cash, never ALM allocations."""

import json
from decimal import Decimal
from importlib.resources import files

SUSDS = "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
SAFE = "0xdfbc82d27aa60e9f55bdfe043a881c18520b71f1"
FOUNDATION = "0x92e4629a4510af5819d7d1601464c233599ff5ec"
SWAP = "0xb32d01d40ec61153fe72311fbab7f32f242bf511f27c7764015695a7de55e2d6"


def reviewed_payees():
    rows = json.loads(files(__package__).joinpath("spark_payees.json").read_text())
    indexed = {(r["tx"], r["log"]): r for r in rows}
    if len(indexed) != len(rows) or len({(r["tx"], r["payment_log"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate Spark payment leg")
    return indexed


def classify(index, tx, log, token, sender, recipient, units, wallets):
    if (tx, log) == (SWAP, 773):
        # Same receipt, log 791 mints 66,495.979984666824577283 sUSDS to the Safe.
        if (token, sender, recipient, units) != (
            USDC,
            SAFE,
            "0xd0a61f2963622e992e6534bde4d52fd0a89f39e0",
            72018830000,
        ):
            raise ValueError("Operating cash conversion differs")
        return (
            "internal-routing",
            Decimal("-72018.83"),
            "Same Safe USDC to sUSDS conversion (mint log 791)",
        )
    r = index.get((tx, log))
    if not r:
        return None
    if (
        (token, sender, recipient, units) != (SUSDS, r["sender"], r["to"], int(r["shares"]))
        or sender not in (SAFE, FOUNDATION)
        or sender not in wallets
        or r["payee"] in wallets
        or Decimal(r["assets"]) <= 0
    ):
        raise ValueError("Operating sUSDS payment differs")
    return (
        "expenses-paid",
        -Decimal(r["assets"]),
        "D-168 external payment at sUSDS convertToAssets, payout log " + str(r["payment_log"]),
    )


def operating_mints():
    return {
        (r["tx"], r["log"]): r
        for r in json.loads(files(__package__).joinpath("spark_operating_mints.json").read_text())
    }


def conversion(record, token, sender, recipient, units):
    from .cash_perimeter import SUSDS_WALLETS

    if (
        sender not in SUSDS_WALLETS
        or record["sender"] != sender
        or recipient != SUSDS
        or record["recipient"] != recipient
        or token != "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
        or int(record["raw"]) != units
        or int(record["shares"]) <= 0
    ):
        raise ValueError("Invalid same-wallet sUSDS conversion")
    return "USDS converted to measured sUSDS in the same wallet, mint log " + str(record["mint"])
