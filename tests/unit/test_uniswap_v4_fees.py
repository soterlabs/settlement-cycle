"""Uniswap V4 LP fees in the settlement value / inflow paths.

v4 has no ``tokensOwed`` / ``Collect``: every ``ModifyLiquidity`` pays the
position's accrued fees to the owner. Value therefore carries the fees still
pending at a boundary, and each modification's payout is an outflow, so
``revenue = Δvalue − Σ inflow`` carries the fees earned over the period.

Checked against mainnet: Spark S62 position 161347, tx 0xb4604054…c45b4
(block 26324144). Principal in was 1,743.812072 USDT + 148.656131 USDS, fees
paid 1,386.297962 USDT + 1,394.892656 USDS, and the ALM's transfers were
357.514111 USDT in and 1,246.236525 USDS out — principal minus fees.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from settle.domain.primes import Address, Chain
from settle.extract import uniswap_v4 as v4
from settle.normalize.positions import (
    _uniswap_v4_inflow_timeseries,
    _uniswap_v4_value,
)
from settle.normalize.sources.uniswap_v4 import (
    RPCUniswapV4PositionSource,
    V4LiquidityFlow,
    V4PositionAmounts,
)

from .test_uniswap_v4 import USDS, USDT, _prime, _v4_venue

Q128 = 1 << 128
UINT256 = 1 << 256


# ----------------------------------------------------------------------------
# math
# ----------------------------------------------------------------------------

def test_fees_owed_is_liquidity_times_growth_delta():
    assert v4.fees_owed(10**18, 0, 5 * Q128) == 5 * 10**18


def test_fees_owed_wraps_like_solidity():
    """Fee growth is uint256 and may wrap; the delta is taken modulo 2**256."""
    assert v4.fees_owed(1, UINT256 - Q128, Q128) == 2


def _growth_inside(tick, *, glob=(1000, 2000), lower=(100, 200), upper=(300, 400),
                   tick_lower=-10, tick_upper=10):
    """Drive ``read_fee_growth_inside`` from a fake storage map."""
    pool_id = b"\x01" * 32
    root = v4._state_slot(pool_id)
    storage = {
        root: ((tick % (1 << 24)) << 160) | 1,
        root + 1: glob[0],
        root + 2: glob[1],
    }
    for t, vals in ((tick_lower, lower), (tick_upper, upper)):
        base = v4._mapping_slot((t % UINT256).to_bytes(32, "big"), root + 4)
        storage[base + 1], storage[base + 2] = vals

    def fake_extsload(chain, pool_manager, slot, block):
        return storage.get(slot % UINT256, 0)

    import settle.extract.uniswap_v4 as mod
    orig = mod._extsload
    mod._extsload = fake_extsload
    try:
        return v4.read_fee_growth_inside.__wrapped__(
            Chain.ETHEREUM, v4.POOL_MANAGER_CANONICAL, pool_id, tick_lower, tick_upper, 1,
        )
    finally:
        mod._extsload = orig


def test_growth_inside_in_range():
    # global − below(lower outside) − above(upper outside)
    assert _growth_inside(0) == (1000 - 100 - 300, 2000 - 200 - 400)


def test_growth_inside_below_range():
    # tick < lower: below = global − lowerOutside; above = upperOutside
    g0 = (1000 - (1000 - 100) - 300) % UINT256
    g1 = (2000 - (2000 - 200) - 400) % UINT256
    assert _growth_inside(-20) == (g0, g1)


def test_growth_inside_above_range():
    # tick ≥ upper: below = lowerOutside; above = global − upperOutside
    g0 = (1000 - 100 - (1000 - 300)) % UINT256
    g1 = (2000 - 200 - (2000 - 400)) % UINT256
    assert _growth_inside(10) == (g0, g1)


# ----------------------------------------------------------------------------
# source: fee payouts per ModifyLiquidity, pending fees
# ----------------------------------------------------------------------------

def _event(block, token_id, delta, log_index=0):
    return v4.V4LiquidityEvent(
        block_number=block, tx_hash="0x" + "ab" * 32, log_index=log_index,
        token_id=token_id, tick_lower=-10, tick_upper=10, liquidity_delta=delta,
    )


class _EventSource(RPCUniswapV4PositionSource):
    def __init__(self, events):
        super().__init__()
        self.events = events

    def _modify_liquidity_events(self, chain_e, pool_manager, pool_id, from_block, to_block,
                                 keep_zero=False):
        return [e for e in self.events if keep_zero or e.liquidity_delta]


ALM_RAW = b"\x16" * 20


def _patch_states(monkeypatch, states, owner=ALM_RAW):
    """``states[(token_id, block)] = (liquidity, last0, last1)``; every NFT is
    held by ``owner``."""
    monkeypatch.setattr(v4, "owner_of", lambda *a: Address(owner))
    def fake(chain, pool_manager, pool_id, position_manager, token_id, lo, hi, block):
        return v4.V4PositionFeeState(*states[(token_id, block)])
    monkeypatch.setattr(v4, "read_position_fee_state", fake)


def _key():
    return v4.V4PoolKey(USDT, USDS, 5, 1, Address.from_str("0x" + "00" * 20))


def test_fee_collection_is_prior_liquidity_times_checkpoint_move(monkeypatch):
    L = 10**12
    _patch_states(monkeypatch, {
        (7, 99): (L, 0, 0),
        (7, 100): (L + 5, 3 * Q128, 4 * Q128),
    })
    out = _EventSource([_event(100, 7, 5)]).fee_collections_in_pool(
        "ethereum", ALM_RAW, [7], _key(), 1, 200,
    )
    assert out == [V4LiquidityFlow(block_number=100, token_id=7, amount0=3 * L, amount1=4 * L)]


def test_mint_pays_no_fee_and_other_token_ids_are_ignored(monkeypatch):
    _patch_states(monkeypatch, {(7, 99): (0, 0, 0), (7, 100): (5, 9 * Q128, 9 * Q128)})

    def not_minted(*a):
        raise AssertionError("ownerOf reverts NOT_MINTED before a mint; must not be read")
    monkeypatch.setattr(v4, "owner_of", not_minted)
    out = _EventSource([_event(100, 7, 5), _event(100, 8, 5, 1)]).fee_collections_in_pool(
        "ethereum", ALM_RAW, [7], _key(), 1, 200,
    )
    assert out == []


def test_modifications_in_one_block_settle_once_at_opening_liquidity(monkeypatch):
    """A decrease + increase in one multicall: one payout for the block, at
    the liquidity held before it (exact when no swap lands in between)."""
    _patch_states(monkeypatch, {(7, 99): (5, 0, 0), (7, 100): (8, 2 * Q128, Q128)})
    src = _EventSource([_event(100, 7, -5), _event(100, 7, 8, 1)])
    assert src.fee_collections_in_pool("ethereum", ALM_RAW, [7], _key(), 1, 200) == [
        V4LiquidityFlow(block_number=100, token_id=7, amount0=10, amount1=5),
    ]


def test_zero_delta_collect_pays_fees(monkeypatch):
    """A plain collect is a zero-delta ModifyLiquidity; it still pays fees."""
    _patch_states(monkeypatch, {(7, 99): (4, 0, 0), (7, 100): (4, Q128, 3 * Q128)})
    src = _EventSource([_event(100, 7, 0)])
    assert src.fee_collections_in_pool("ethereum", ALM_RAW, [7], _key(), 1, 200) == [
        V4LiquidityFlow(block_number=100, token_id=7, amount0=4, amount1=12),
    ]
    assert src.liquidity_flows_in_pool("ethereum", [7], _key(), 1, 200) == []


def test_zero_delta_logs_decode_only_on_request():
    data = "0x" + "".join(f"{x % UINT256:064x}" for x in (-10, 10, 0, 7))
    log = {"blockNumber": 5, "transactionHash": "0x01", "logIndex": 0, "data": data}
    assert v4.decode_modify_liquidity_log(log) is None
    assert v4.decode_modify_liquidity_log(log, keep_zero=True).liquidity_delta == 0


def test_liquidity_checkpoint_mismatch_refuses(monkeypatch):
    _patch_states(monkeypatch, {(7, 99): (5, 0, 0), (7, 100): (7, 0, 0)})
    with pytest.raises(ValueError, match="checkpoint mismatch"):
        _EventSource([_event(100, 7, 1)]).fee_collections_in_pool(
            "ethereum", ALM_RAW, [7], _key(), 1, 200,
        )


def test_pending_fees_use_growth_since_last_checkpoint(monkeypatch):
    L = 10**12
    pos = v4.V4Position(token_id=7, pool_key=_key(), tick_lower=-10, tick_upper=10, liquidity=L)
    monkeypatch.setattr(v4, "read_slot0", lambda *a: v4.V4Slot0(1 << 96, 0))
    monkeypatch.setattr(v4, "read_position", lambda *a, **k: pos)
    monkeypatch.setattr(v4, "read_position_fee_state",
                        lambda *a: v4.V4PositionFeeState(L, Q128, 2 * Q128))
    monkeypatch.setattr(v4, "read_fee_growth_inside", lambda *a: (3 * Q128, 2 * Q128))
    out = RPCUniswapV4PositionSource().pending_fees_in_pool(
        "ethereum", b"\x00" * 20, [7], _key(), 1,
    )
    assert [(p.amount0, p.amount1) for p in out] == [(2 * L, 0)]


def test_pending_fees_refuse_on_liquidity_disagreement(monkeypatch):
    pos = v4.V4Position(token_id=7, pool_key=_key(), tick_lower=-10, tick_upper=10, liquidity=5)
    monkeypatch.setattr(v4, "read_slot0", lambda *a: v4.V4Slot0(1 << 96, 0))
    monkeypatch.setattr(v4, "read_position", lambda *a, **k: pos)
    monkeypatch.setattr(v4, "read_position_fee_state", lambda *a: v4.V4PositionFeeState(6, 0, 0))
    with pytest.raises(ValueError, match="PoolManager liquidity"):
        RPCUniswapV4PositionSource().pending_fees_in_pool(
            "ethereum", b"\x00" * 20, [7], _key(), 1,
        )


# ----------------------------------------------------------------------------
# settlement value / inflow
# ----------------------------------------------------------------------------

class _FeeSource:
    def __init__(self, positions=(), pending=(), flows=(), collections=()):
        self.positions, self.pending = list(positions), list(pending)
        self.flows, self.collections = list(flows), list(collections)

    def positions_in_pool(self, chain, owner, token_ids, pool_key, block):
        return self.positions

    def pending_fees_in_pool(self, chain, owner, token_ids, pool_key, block):
        return self.pending

    def liquidity_flows_in_pool(self, chain, token_ids, pool_key, from_block, to_block):
        return self.flows

    def fee_collections_in_pool(self, chain, owner, token_ids, pool_key, from_block, to_block):
        return self.collections


def test_value_includes_pending_fees():
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    src = _FeeSource(
        positions=[V4PositionAmounts(1, USDT, USDS, 1_000 * 10**6, 2_000 * 10**18)],
        pending=[V4PositionAmounts(1, USDT, USDS, 3 * 10**6, 4 * 10**18)],
    )
    assert _uniswap_v4_value(_prime(), venue, block=1, source=src) == Decimal("3007")


def test_fee_payouts_are_outflows_so_revenue_carries_them():
    """Fees paid at a modification leave the venue: inflow = principal − fees."""
    from datetime import date
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    src = _FeeSource(
        flows=[V4LiquidityFlow(100, 1, 1_743_812_072, 148_656_131 * 10**12)],
        collections=[V4LiquidityFlow(100, 1, 1_386_297_962, 1_394_892_656 * 10**12)],
    )
    df = _uniswap_v4_inflow_timeseries(
        _prime(), venue, from_block=1, to_block=200, source=src,
        block_to_date=lambda b: date(2026, 11, 2),
    )
    assert len(df) == 1
    # ALM transfers in tx 0xb4604054…: +357.514111 USDT in, 1,246.236525 USDS out.
    assert df["daily_inflow"].iloc[0] == Decimal("357.514110") - Decimal("1246.236525")


def test_sources_without_fee_reads_value_principal_only():
    """Fakes / sources lacking the optional fee reads keep the old behaviour."""
    class _Old:
        def positions_in_pool(self, chain, owner, token_ids, pool_key, block):
            return [V4PositionAmounts(1, USDT, USDS, 10**6, 0)]
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    assert _uniswap_v4_value(_prime(), venue, block=1, source=_Old()) == Decimal("1")


def test_saved_results_declare_their_v4_fee_basis():
    """Saved results carry the marker; compute sets it from the sources it
    used, and results saved before the field existed decode as False."""
    import dataclasses
    from settle.domain.monthly_pnl import MonthlyPnL
    from settle.revenue.financial_amms import v4_fees_in_msc
    assert v4_fees_in_msc({"spark_v4_fees_in_msc": True}, False, "S62")
    assert not v4_fees_in_msc({}, False, "S62")
    field = {f.name: f for f in dataclasses.fields(MonthlyPnL)}["v4_lp_fees_in_revenue"]
    assert field.default is False


def test_half_fee_capable_source_is_refused():
    from settle.normalize.prices import UnsupportedPricingError

    class _Half:
        def positions_in_pool(self, chain, owner, token_ids, pool_key, block):
            return [V4PositionAmounts(1, USDT, USDS, 10**6, 0)]

        def pending_fees_in_pool(self, chain, owner, token_ids, pool_key, block):
            return []
    venue = _v4_venue(currency0=USDT, currency1=USDS)
    with pytest.raises(UnsupportedPricingError, match="both or neither"):
        _uniswap_v4_value(_prime(), venue, block=1, source=_Half())


def test_payouts_while_another_address_held_the_nft_are_ignored(monkeypatch):
    _patch_states(monkeypatch, {(7, 99): (5, 0, 0), (7, 100): (5, Q128, Q128)}, owner=b"\x99" * 20)
    assert _EventSource([_event(100, 7, 0)]).fee_collections_in_pool(
        "ethereum", ALM_RAW, [7], _key(), 1, 200,
    ) == []


def test_published_summary_note_marks_fee_inclusive_venues():
    from settle.load.summary import V4_FEES_NOTE
    from settle.revenue.financial_amms import v4_fees_in_msc
    text = "## Per-venue\n\n|...|\n\n" + V4_FEES_NOTE.format(venues="S61, S62") + "\n"
    assert v4_fees_in_msc({"raw_summary": text}, True, "S62")
    assert not v4_fees_in_msc({"raw_summary": text}, True, "S66")
    assert not v4_fees_in_msc({"raw_summary": "## Per-venue\n", "cutoff": "2026-11-30"}, True, "S62")


def test_summary_names_only_fee_inclusive_v4_venues_shown():
    from settle.load.summary import _v4_fee_venues
    rows = [{"venue_id": v} for v in ("S1", "S62", "S61")]
    assert _v4_fee_venues({"prime_id": "spark", "v4_lp_fees_in_revenue": True}, rows) == ["S61", "S62"]
    assert _v4_fee_venues({"prime_id": "spark"}, rows) == []
