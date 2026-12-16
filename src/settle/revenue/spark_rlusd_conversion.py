"""D-277: reviewed RLUSD swap results at par, separate from issuer rewards.

The August and September ledger pairs both ERC-20 transfers across the ALM
boundary in each transaction. It includes Uniswap V4 swap pairs and the
RLUSD/USDC converter. Pool liquidity changes and reward payments are excluded.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from functools import cache
from importlib.resources import files

from .verification import digest

METRIC = "investment.venue.rlusd_conversion"
RLUSD = "0x8292bb45bf1ee4d140127049757c2e0ff06317ed"
CASH_BY_POOL = {
    "0x000000000004444c5dc75cb358380d2e3de08a90": "0xdc035d45d973e3ec169d2276ddab16f1e407384f",
    "0xd001ae433f254283fece51d4acce8c53263aa186": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
}


@cache
def proof():
    path = files(__package__).joinpath("spark_rlusd_conversion_transfers.v1.json")
    data = json.loads(path.read_text())
    seen = set()
    for pair in data["pairs"]:
        sent, received = pair["sent"], pair["received"]
        events = {(pair["tx_hash"], leg["log_index"]) for leg in (sent, received)}
        if (
            {sent["token"], received["token"]} != {RLUSD, CASH_BY_POOL[pair["pool"]]}
            or sent["log_index"] >= received["log_index"]
            or not Decimal(sent["amount_usd"]) < 0 < Decimal(received["amount_usd"])
            or seen.intersection(events)
        ):
            raise ValueError("Invalid reviewed RLUSD swap pair")
        seen.update(events)
    return data["pairs"], digest(data)


def monthly(cutoff):
    from .spark_autumn_yield import MONTHS, monthly as autumn
    if cutoff in MONTHS:
        return autumn(cutoff, conversion=True)
    if cutoff[:7] not in ("2026-08", "2026-09"):
        return None
    pairs, source = proof()
    selected = []
    for pair in pairs:
        day = datetime.fromtimestamp(pair["timestamp"], UTC).date().isoformat()
        if day[:7] == cutoff[:7] and day <= cutoff:
            selected.append(pair)
    with localcontext() as ctx:
        ctx.prec = 100
        value = sum(
            (Decimal(pair[k]["amount_usd"]) for pair in selected for k in ("sent", "received")),
            Decimal(0),
        )
    return dict(
        status="available", quality="supported", value=str(value),
        basis="D-277: verified RLUSD conversion legs at par; excludes issuer rewards",
        source_paths=["spark_rlusd_conversion_transfers.v1.json", source],
        pair_count=len(selected),
    )
