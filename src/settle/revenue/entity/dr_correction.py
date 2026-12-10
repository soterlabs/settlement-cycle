"""Reconciliation II: earned-month DR shortfall after actual partner receipts."""

import csv
import hashlib
import io
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import lru_cache
from importlib.resources import files

from ..cash_flow.collector import TRANSFER, rpc
from ..verification import digest
from .direct_dr import TOKEN, TX
from .official_sources import tables
from .posted_demand import number

PARTNERS = {
    "0x616de58c011f8736fa20c7ae5352f7f6fb9f0669",
    "0x5a74cb32d36f2f517db6f7b0a0591e09b22cde69",
    "0x6467e807db1e71b9ef04e0e3afb962e4b0900b2b",
    "0x447bf9d1485abdc4c1778025dfdfbe8b894c3796",
}
DEFI_SAVER = "0x6467e807db1e71b9ef04e0e3afb962e4b0900b2b"
TRUEUP_TX = "0x6b9dcb6e04ddc3c5b98fad38fa291297f7d1be78d09a77491ce9106a61cf90e8"


def received(receipt, tx, recipients):
    if (
        not receipt
        or receipt.get("status") != "0x1"
        or receipt.get("transactionHash", "").lower() != tx
    ):
        raise ValueError("Partner DR receipt unavailable or reverted")
    logs = []
    identities = set()
    for r in receipt["logs"]:
        topics = r.get("topics", [])
        if (
            r.get("address", "").lower() != TOKEN
            or len(topics) != 3
            or topics[0].lower() != TRANSFER
            or "0x" + topics[2][-40:].lower() not in recipients
        ):
            continue
        identity = int(r["logIndex"], 16)
        if (
            identity in identities
            or r.get("removed")
            or r["blockHash"] != receipt["blockHash"]
            or r["transactionHash"].lower() != tx
        ):
            raise ValueError("Invalid partner payment proof")
        identities.add(identity)
        logs.append(r)
    if not logs:
        raise ValueError("No verified partner DR transfers")
    return Decimal(sum(int(r["data"], 16) for r in logs)) / 10**18, logs


def calculate(february_receipt, defisaver_receipt):
    root = files(__package__).joinpath("inputs")
    raw = root.joinpath("skybase-dr-reconciliation.csv").read_bytes()
    meta = json.loads(root.joinpath("skybase-dr-reconciliation.source.json").read_text())
    if hashlib.sha256(raw).hexdigest() != meta["selected_sha256"]:
        raise ValueError("DR earning input hash differs")
    source_tables, post_hash = tables(28150)
    matches = [r for t in source_tables for r in t["rows"] if r and r[0] == "DR owed to Skybase"]
    if len(matches) != 1:
        raise ValueError("Posted DR shortfall is not unique")
    total = number(matches[0][-1])
    with localcontext() as ctx:
        ctx.prec = 100
        feb, feb_logs = received(february_receipt, TX, PARTNERS)
        ds, ds_logs = received(defisaver_receipt, TRUEUP_TX, {DEFI_SAVER})
        calculated, paid = defaultdict(Decimal), defaultdict(Decimal)
        ds_weights = {}
        seen = set()
        for r in csv.DictReader(io.StringIO(raw.decode())):
            key = r["month"], r["ref_code"]
            if key in seen:
                raise ValueError("Duplicate DR input")
            seen.add(key)
            if r["ref_code"] == "10000":
                continue
            calculated[r["month"]] += number(r["calculated_dr_usd"])
            paid[r["month"]] += number(r["paid_dr_usd"] or "0")
            if r["ref_code"] == "1002":
                ds_weights[r["month"]] = number(r["calculated_dr_usd"])
        denom = ds_weights["2026-03"] + ds_weights["2026-04"]
        if denom <= 0 or len(calculated) != 5:
            raise ValueError("Missing DR earning weights")
        direct = {"2026-02": feb, **{m: ds * ds_weights[m] / denom for m in ["2026-03", "2026-04"]}}
        residual = {m: calculated[m] - paid[m] - direct.get(m, 0) for m in sorted(calculated)}
        summed = sum(residual.values())
        if summed <= 0 or total <= 0:
            raise ValueError("Invalid DR shortfall weights")
        values = {
            m: (total * v / summed).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            for m, v in residual.items()
        }
        values[max(values)] += total - sum(values.values())
        evidence = dict(
            source=meta,
            post_hash=post_hash,
            partner_receipts=feb_logs + ds_logs,
            residual_weights={m: str(v) for m, v in residual.items()},
        )
        return dict(
            by_month={m: str(v) for m, v in values.items()},
            evidence=evidence,
            evidence_hash=digest(evidence),
            quality="estimate",
        )


@lru_cache(maxsize=1)
def collect():
    return calculate(
        rpc("ethereum", "eth_getTransactionReceipt", [TX]),
        rpc("ethereum", "eth_getTransactionReceipt", [TRUEUP_TX]),
    )
