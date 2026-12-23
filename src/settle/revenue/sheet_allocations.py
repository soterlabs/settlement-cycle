"""Spark allocations the Sheet of 22 Dec 2026 holds and the engine does not measure (accounting-reference 505f039).

* D-047: what the XLayer ALM Proxy and the XLayer Savings USDC deposits are deployed into is an
  allocation at closing value, its yield Allocation revenue. Spark Blue Chip USDC (XLayer, Morpho
  vault ``0xdb6c283f``) from November 2026.
* D-056: sUSDC inside an ALM Proxy is an allocation; its yield is Allocation revenue (the balance
  sheet already holds it as ``position.pau_susdc``).
* D-063, D-064, D-193: from 26 May 2026 Sky's part of the Uniswap v4 USDT / USDS pool is what the
  settlement charged; the fees it did not charge are Spark's income, and fees earned and not yet
  collected are in the position. Live statements read the uncollected fees from the stored closing
  (``ownership.S62.excluded_sky_fees``).
* D-070, D-302: USDG the Ethereum and Robinhood ALM Proxies hold is an allocation.
* D-069, D-316: sDAI held outside the ALM Proxies is Cash, at its DAI value.

Statements built from the Sheet of 22 Dec 2026 carry them; earlier retained selections reproduce.
"""

import json
from decimal import Decimal
from functools import lru_cache
from importlib.resources import files

from .verification import digest

INPUT = "sheet_allocations_2026.v1.json"
BASIS = "approved_sheet_allocations_by_month"


@lru_cache(maxsize=1)
def source():
    data = json.loads(files(__package__).joinpath(INPUT).read_text())
    if (
        data.get("schema_version") != "sheet-allocations.v1"
        or data.get("year") != 2026
        or data.get("prime") != "spark"
    ):
        raise ValueError("Sheet allocations input scope differs")
    return data


def policy_hash():
    return digest(source())


def through():
    """The Sheet's last month. Later months are not in it: their amounts are unknown, not nil."""
    return source()["through"]


BEYOND = "After the Sheet of 22 Dec 2026, which runs to November 2026"


def income():
    return source()["income"]


def balance():
    return source()["balance"]


def months(spec):
    return {month: Decimal(value) for month, value in spec["months"].items()}
