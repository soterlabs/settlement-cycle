"""Skybase catch-up: original referral weights, actual transfer, earned periods.

The payout records are primary settlement inputs, not financial statements.
No monthly allocation from accounting-reference is read or retained.
"""

import calendar
import csv
import hashlib
import io
import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import lru_cache
from importlib.resources import files

from ..cash_flow.collector import TRANSFER, rpc
from ..verification import digest
from .project import known

TX = "0xfdcf740aa83b602b6c67184e9a220787d3104784faa5134ab42f45428353a1ba"
PAYER = "0x210cfcf53d1f9648c1c4dcaee677f0cb06914364"
RECIPIENT = "0x58b945c8ce34bd8cea3fc0437626f9f87d58a621"
TOKEN = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"


def weights():
    root = files(__package__).joinpath("inputs")
    raw = root.joinpath("skybase-referral-payouts.csv").read_bytes()
    meta = json.loads(root.joinpath("skybase-referral-payouts.source.json").read_text())
    if hashlib.sha256(raw).hexdigest() != meta["selected_sha256"]:
        raise ValueError("Referral source hash differs")
    rows = list(csv.reader(io.StringIO(raw.decode())))
    if len(rows) != 3 or {r[0] for r in rows[1:]} != {"0", "1"}:
        raise ValueError("Referral code scope differs")
    result = {}
    for i, label in enumerate(rows[0]):
        try:
            month = datetime.strptime(label, "%b %Y").strftime("%Y-%m")
        except ValueError:
            continue
        if "2024-09" <= month <= "2026-01":
            value = sum((Decimal(r[i].replace(",", "")) for r in rows[1:]), Decimal(0))
            if not value.is_finite() or value < 0 or month in result:
                raise ValueError("Invalid referral weight")
            result[month] = value
    if len(result) != 17:
        raise ValueError("Missing referral earning periods")
    return result, meta


def allocate(paid, periods):
    """Scale source weights to actual cash; the last month absorbs cent rounding."""
    with localcontext() as ctx:
        ctx.prec = 100
        total = sum(periods.values(), Decimal(0))
        if not paid.is_finite() or paid <= 0 or total <= 0 or abs(total - paid) > Decimal("1.50"):
            raise ValueError("Payout weights do not explain this transfer")
        result = {
            m: (paid * w / total).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            for m, w in sorted(periods.items())
        }
        last = max(m for m, weight in periods.items() if weight)
        result[last] += paid - sum(result.values(), Decimal(0))
    return result


def calculate(receipt):
    if (
        not receipt
        or receipt.get("status") != "0x1"
        or receipt.get("transactionHash", "").lower() != TX
    ):
        raise ValueError("DR catch-up receipt unavailable or reverted")
    logs = []
    seen = set()
    for log in receipt["logs"]:
        topics = log.get("topics", [])
        if (
            log.get("address", "").lower() != TOKEN
            or len(topics) != 3
            or topics[0].lower() != TRANSFER
            or "0x" + topics[1][-40:].lower() != PAYER
            or "0x" + topics[2][-40:].lower() != RECIPIENT
        ):
            continue
        identity = int(log["logIndex"], 16)
        if (
            identity in seen
            or log.get("removed")
            or log.get("transactionHash", "").lower() != TX
            or log.get("blockHash") != receipt.get("blockHash")
            or log.get("blockNumber") != receipt.get("blockNumber")
        ):
            raise ValueError("Invalid catch-up receipt evidence")
        seen.add(identity)
        logs.append(log)
    if not logs:
        raise ValueError("No matching Skybase DR transfer")
    with localcontext() as ctx:
        ctx.prec = 100
        paid = Decimal(sum(int(log["data"], 16) for log in logs)) / 10**18
        periods, meta = weights()
        allocated = allocate(paid, periods)
    evidence = {
        "source": meta,
        "transaction": TX,
        "logs": logs,
        "receipt_block_hash": receipt["blockHash"],
    }
    return {
        "schema_version": "earned-referral-catchup.v1",
        "paid": str(paid),
        "by_month": {m: str(v) for m, v in allocated.items()},
        "opening_2026": str(sum((v for m, v in allocated.items() if m < "2026-01"), Decimal(0))),
        "evidence": evidence,
        "evidence_hash": digest(evidence),
    }


@lru_cache(maxsize=1)
def collect():
    return calculate(rpc("ethereum", "eth_getTransactionReceipt", [TX]))


def earned(cutoff, fact):
    month = str(cutoff)[:7]
    if cutoff.day != calendar.monthrange(cutoff.year, cutoff.month)[1]:
        return known(reason="Catch-up entitlement is supplied by complete calendar month")
    value = fact["by_month"].get(month, "0")
    return known(value, quality="estimate", refs=[fact["evidence_hash"]])
