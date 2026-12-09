"""USDS-paired Uniswap v4 pools are marked at the pool's own price.

USDS is the unit; the other stable is worth the pool price, not par. At par,
every net swap through a range that sits off 1.0 books a fictitious gain or
loss (Spark S62, Nov 2026: −$1,127 at par, −$253 at the pool price, before
LP fees).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

from settle.normalize.positions import (
    _uniswap_v4_inflow_timeseries,
    _uniswap_v4_value,
    _v4_unit_prices,
    _venue_v4_pool_key,
)
from settle.normalize.sources.uniswap_v4 import V4LiquidityFlow, V4PositionAmounts

from .test_uniswap_v4 import PYUSD, USDS, USDT, _prime, _v4_venue


def _sqrt_price(usds_per_usdt: str) -> int:
    """sqrtPriceX96 for a USDT(6)/USDS(18) pool at a whole-token price."""
    with localcontext() as ctx:
        ctx.prec = 80
        return int((Decimal(usds_per_usdt) * Decimal(10) ** 12).sqrt() * Decimal(2) ** 96)


class _PricedSource:
    def __init__(self, prices, positions=(), flows=()):
        self.prices, self.positions, self.flows = prices, list(positions), list(flows)

    def pool_sqrt_price(self, chain, pool_key, block):
        return self.prices[block]

    def positions_in_pool(self, chain, owner, token_ids, pool_key, block):
        return self.positions

    def liquidity_flows_in_pool(self, chain, token_ids, pool_key, from_block, to_block):
        return self.flows


def _close(a, b, tol="1e-12"):
    return abs(Decimal(a) - Decimal(b)) < Decimal(tol)


def test_non_usds_leg_is_marked_at_pool_price():
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    p0, p1 = _v4_unit_prices(venue, _PricedSource({1: _sqrt_price("0.999")}),
                             _venue_v4_pool_key(venue), (6, 18), 1)
    assert _close(p0, "0.999") and p1 == 1


def test_usds_as_currency0_inverts_the_price():
    venue = _v4_venue(currency0=USDS, currency1=USDT)
    # token1/token0 raw = 1/0.999 × 1e-12 for USDS(18)/USDT(6)
    with localcontext() as ctx:
        ctx.prec = 80
        sqrt = int((Decimal(1) / Decimal("0.999") * Decimal(10) ** -12).sqrt() * Decimal(2) ** 96)
    p0, p1 = _v4_unit_prices(venue, _PricedSource({1: sqrt}), _venue_v4_pool_key(venue), (18, 6), 1)
    assert p0 == 1 and _close(p1, "0.999")


def test_pools_without_usds_or_price_reads_stay_at_par():
    venue = _v4_venue(currency0=PYUSD, currency1=USDT)
    assert _v4_unit_prices(venue, _PricedSource({1: _sqrt_price("0.5")}),
                           _venue_v4_pool_key(venue), (6, 6), 1) == (1, 1)
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    assert _v4_unit_prices(venue, object(), _venue_v4_pool_key(venue), (6, 18), 1) == (1, 1)


def test_value_marks_usdt_at_pool_price():
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    src = _PricedSource({7: _sqrt_price("0.999")}, positions=[
        V4PositionAmounts(1, USDT, USDS, 1_000_000 * 10**6, 500_000 * 10**18)])
    assert _close(_uniswap_v4_value(_prime(), venue, block=7, source=src), "1499000", "1e-6")


def test_each_flow_is_priced_at_its_own_block():
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    src = _PricedSource({10: _sqrt_price("0.999"), 20: _sqrt_price("0.998")}, flows=[
        V4LiquidityFlow(10, 1, 1_000 * 10**6, 0),
        V4LiquidityFlow(20, 1, -1_000 * 10**6, 0),
    ])
    df = _uniswap_v4_inflow_timeseries(
        _prime(), venue, from_block=1, to_block=30, source=src,
        block_to_date=lambda b: date(2026, 11, 1 if b == 10 else 2),
    )
    assert _close(df["daily_inflow"].iloc[0], "999", "1e-6")
    assert _close(df["daily_inflow"].iloc[1], "-998", "1e-6")
