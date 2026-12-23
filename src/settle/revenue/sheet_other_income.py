"""Other income the Sheet of 22 Dec 2026 books and the engine does not measure (accounting-reference 505f039).

* D-259, Unidentified receipts: stablecoins from outside senders not identified, Other income in the
  month received (Spark and Grove; the receipts and their transactions are pinned).
* D-284 and D-297, Gains (losses) on stablecoin swaps: what came in less what went out, at $1 each
  (Spark; the Sheet's monthly amounts, from its classified wallet and ALM legs).
* D-028, D-055 and D-308, Other interest income: interest on savings tokens held outside the
  allocation system, and the interest only on swept fee tokens over non-stable assets (Spark). The
  Sheet's row also holds the 3F x Steakhouse USDC vault (D-285) and SKY staking rewards; the engine
  measures both on their own lines, so they are not added again.
* D-239, Savings ETH, net: the engine's own net of the Savings ETH vault's assets and what it owes
  depositors, in gains every month (``financial_spark_review``).

Statements built from the Sheet of 22 Dec 2026 carry them; earlier retained selections reproduce.
"""

import json
from decimal import Decimal
from functools import lru_cache
from importlib.resources import files

from .verification import digest

INPUT = "sheet_other_income_2026.v1.json"
LINES = {
    "unidentified_receipts": ("other_income.unidentified_receipts", "Unidentified receipts", "receipt"),
    "stablecoin_swaps": ("other_income.stablecoin_swaps", "Gains (losses) on stablecoin swaps", "accrual"),
    "other_interest": ("other_income.other_interest", "Other interest income", "accrual"),
}
# Interest that stays in a position the balance sheet holds outside cash: reversed in the cash flow.
INTEREST_IN_POSITIONS = ("subproxy_savings_tokens", "swept_savings_tokens")
INTEREST_IN_NONSTABLE = ("nonstable_fee_tokens",)
INTEREST_ADDED = ("cash_savings_tokens", *INTEREST_IN_POSITIONS, *INTEREST_IN_NONSTABLE)


@lru_cache(maxsize=1)
def source():
    data = json.loads(files(__package__).joinpath(INPUT).read_text())
    if data.get("schema_version") != "sheet-other-income.v1" or data.get("year") != 2026:
        raise ValueError("Sheet other income input scope differs")
    return data


def policy_hash():
    return digest(source())


def through():
    """The Sheet's last month. Later months are not in it: their amounts are unknown, not nil."""
    return source()["through"]


BEYOND = "After the Sheet of 22 Dec 2026, which runs to November 2026"


def months(prime, row):
    """The row's amount by month, for ``prime``."""
    data = source()["primes"].get(prime, {})
    result = {}
    if row == "unidentified_receipts":
        for receipt in data.get(row, {}).get("receipts", []):
            result[receipt["month"]] = result.get(receipt["month"], Decimal(0)) + Decimal(receipt["amount"])
    elif row == "stablecoin_swaps":
        result = {m: Decimal(v) for m, v in data.get(row, {}).get("months", {}).items()}
    elif row == "other_interest":
        result = parts(prime, INTEREST_ADDED)
    else:
        raise ValueError(f"Unknown Sheet other income row: {row}")
    return result


def parts(prime, keys):
    data = source()["primes"].get(prime, {}).get("other_interest", {}).get("parts", {})
    result = {}
    for key in keys:
        for month, value in data.get(key, {}).items():
            result[month] = result.get(month, Decimal(0)) + Decimal(value)
    return result
