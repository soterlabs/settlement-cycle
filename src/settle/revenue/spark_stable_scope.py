"""Reviewed Spark depositor coverage beyond the six gross savings series.

Amounts are microdollars. Exclude Ops' own interest, then include satellite
vault accrual net of actual deposits and withdrawals (including paid interest).
Never carry a reviewed adjustment forward to an unobserved close.
"""

import json
from calendar import monthrange
from datetime import date
from decimal import Decimal
from importlib.resources import files

from .verification import digest


def monthly(cutoff):
    day = date.fromisoformat(cutoff)
    if day.day != monthrange(day.year, day.month)[1]:
        return None
    data = json.loads(files(__package__).joinpath("spark_stable_scope.json").read_text())
    rows = data.get(cutoff[:7])
    if not rows:
        return None
    units = {"usdc": 0, "usdt": 0}
    for key, r in rows.items():
        if key == "ops":
            start, end = r["opening"], r["closing"]
            _, _, assets, shares = r.get("burn", [None, None, 0, 0])
            if start[1] - shares != end[1] or start[0] >= end[0]:
                raise ValueError("Unexplained Ops share movement")
            interest = end[2] - start[2] + assets
            units["usdc"] -= interest
        else:
            asset = {
                "spUSDT (Arbitrum)": "usdt",
                "spUSDT (XLayer)": "usdt",
                "spUSDC (XLayer)": "usdc",
            }[key]
            interest = r["closing"] - r["opening"] - sum(r["flows"].values())
            units[asset] += interest
        if interest < 0:
            raise ValueError("Unexplained negative Savings accrual")
    return {
        "proof": digest(rows),
        "cutoff": cutoff,
        "adjustments": {asset: str(Decimal(value) / 10**6) for asset, value in units.items()},
    }
