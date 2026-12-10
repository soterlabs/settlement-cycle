"""Historical Chronicle earning periods from farm balances and onchain SSR.

The published backlog used the original daily APY formula. This reporting-only
reconstruction deliberately does not change MSC's later nominal-APR convention.
Only original settlement entitlement records, not statement outputs, are used
as aggregate receipt controls and cent-rounding allocation totals.
"""

import json
from datetime import date, timedelta
from decimal import Decimal, localcontext
from functools import lru_cache
from pathlib import Path

from ...compute._helpers import cum_at_or_before, ssr_at_or_before
from ...domain.primes import Address, Chain
from ...extract import rpc
from ...normalize.registry import get_balance_source, get_ssr_source
from ..spark_onchain import certified_boundary
from ..verification import canonical, digest
from .direct_dr import allocate

FARM = "0x10ab606b067c9c461d8893c47c7512472e19e2ce"
USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
START = date(2025, 7, 24)
END = date(2026, 5, 31)
SOURCE_PATH = Path(__file__).resolve().parents[4] / "reconciliation" / "forum_data.json"


def calculate(balances, rates, start=START, end=END):
    if balances.empty or rates.empty or balances["cum_balance"].min() < 0:
        raise ValueError("Chronicle needs complete nonnegative balance/rate histories")
    if balances["block_date"].min() >= start:
        raise ValueError("Chronicle opening farm holdings must precede accrual start")
    result, factors = {}, {}
    with localcontext() as context:
        context.prec = 80
        day = start
        while day <= end:
            rate = ssr_at_or_before(rates, day)
            if rate not in factors:
                factors[rate] = (1 + (rate + Decimal(".003")) * Decimal(".20")) ** (
                    Decimal(1) / 365
                ) - 1
            month = str(day)[:7]
            result[month] = (
                result.get(month, Decimal(0))
                + cum_at_or_before(balances, "cum_balance", day) * factors[rate]
            )
            day += timedelta(days=1)
    return result


@lru_cache(maxsize=1)
def collect():
    pin = certified_boundary("ethereum", END, 64)
    balances = get_balance_source("hypersync").cumulative_balance_timeseries(
        "ethereum",
        Address.from_str(USDS).value,
        Address.from_str(FARM).value,
        date(2024, 9, 1),
        pin,
    )
    rates = get_ssr_source("hypersync").ssr_history(date(2024, 9, 1), pin)
    with localcontext() as context:
        context.prec = 100
        raw = rpc.balance_of(Chain.ETHEREUM, Address.from_str(USDS), Address.from_str(FARM), pin)
        if cum_at_or_before(balances, "cum_balance", END) * 10**18 != raw:
            raise ValueError("Chronicle full transfer history differs from pinned farm balance")
        calculated = calculate(balances, rates)
        original = json.loads(SOURCE_PATH.read_text())
        payments = original["cp"]["subproxy"]
        april_paid, may_paid = Decimal(str(payments["2026-04"])), Decimal(str(payments["2026-05"]))
        backlog = sum((v for m, v in calculated.items() if m <= "2026-03"), Decimal(0))
        if abs(backlog - april_paid) > Decimal(".01") or abs(
            calculated["2026-04"] + calculated["2026-05"] - may_paid
        ) > Decimal(".01"):
            raise ValueError(
                "Historical Chronicle formula does not explain posted aggregate payments"
            )
        # February/March are separate earning months inside the April payment.
        values = {m: v.quantize(Decimal(".01")) for m, v in calculated.items() if m >= "2026-02"}
        prior_paid = april_paid - values["2026-02"] - values["2026-03"]
        values.update(allocate(prior_paid, {m: v for m, v in calculated.items() if m <= "2026-01"}))
    evidence = dict(
        method="historical_daily_APY_20pct_of_SSR_plus_30bps",
        farm=FARM,
        token=USDS,
        block=pin,
        closing_raw=str(raw),
        original_settlement_source_hash=digest(original),
        balances=canonical(balances.to_dict("records")),
        rates=canonical(rates.to_dict("records")),
    )
    return dict(
        monthly={m: str(v) for m, v in values.items()},
        evidence=evidence,
        evidence_hash=digest(evidence),
    )
