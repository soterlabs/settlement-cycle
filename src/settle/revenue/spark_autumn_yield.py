"""Reviewed Ethereum PAU sUSDC and ALM RLUSD swaps, October and November 2026.

Raw stock rows are block, shares, USDC assets. Vault flows are block, tx, log,
signed USDC and shares. Swaps are block, tx, swap log, two ALM transfer logs,
signed RLUSD and USDS. All amounts use token-native integer units.
"""

import json
from decimal import Decimal
from functools import cache
from importlib.resources import files

from .verification import digest

MONTHS = ("2026-10-31", "2026-11-30")
KEY = "investment.venue.pau_susdc"
FILE = "spark_autumn_yield.json"


@cache
def evidence():
    return json.loads(files(__package__).joinpath(FILE).read_text())


def calculate(data, cutoff):
    index = MONTHS.index(cutoff)
    (lo, shares, assets), (hi, end_shares, end_assets) = data["stocks"][index : index + 2]
    flows = [row for row in data["flows"] if lo < row[0] <= hi]
    swaps = [row for row in data["swaps"] if lo < row[0] <= hi]
    seen = set()
    for _, tx, log, principal, units in flows:
        if (tx, log) in seen or principal * units <= 0:
            raise ValueError("Invalid vault flow")
        seen.add((tx, log))
    if not flows or end_shares - shares != sum(row[-1] for row in flows):
        raise ValueError("sUSDC share movement mismatch")
    for _, tx, swap, i, j, a, b in swaps:
        ids = {(tx, k) for k in (swap, i, j)}
        if seen & ids or swap >= min(i, j) or abs(i - j) != 1 or a * b >= 0:
            raise ValueError("Invalid swap legs")
        seen.update(ids)
    if not swaps:
        raise ValueError("Missing swap evidence")
    net = end_assets - assets - sum(r[-2] for r in flows)
    change = sum(r[-2] + r[-1] for r in swaps)
    return Decimal(net).scaleb(-6), Decimal(change).scaleb(-18)


def monthly(cutoff, *, conversion=False):
    if cutoff not in MONTHS:
        return None
    data = evidence()
    yield_usd, swap_usd = calculate(data, cutoff)
    return dict(
        status="available",
        quality="supported",
        value=str(swap_usd if conversion else yield_usd),
        basis=(
            "RLUSD and USDS swap legs at par, excluding liquidity and rewards"
            if conversion
            else "Ethereum PAU sUSDC change in convertToAssets less net deposits"
        ),
        source_paths=[FILE, digest(data)],
    )
