"""Uniswap V4 position source.

Reads the v4 LP positions a holder owns (token ids supplied by config — v4's
PositionManager isn't enumerable), filters to a target pool, and computes each
position's ``(amount0, amount1)`` via the shared V3 tick math. The
``normalize.prices``/``positions`` layer then converts amounts to USD (par for
the stable pairs in scope).

Two reads:

* ``positions_in_pool`` — snapshot holdings (principal at the current price).
* ``liquidity_flows_in_pool`` — signed capital flow per ``ModifyLiquidity``
  event, converting ``liquidityDelta`` to token amounts at the event block's
  price (mirrors the V3 inflow path so revenue = Δvalue − Σ inflow holds even
  when positions are minted/burned mid-period).

LP fees (two more reads, used by the settlement value / inflow paths):

* ``pending_fees_in_pool`` — fees a position has earned since its last
  modification, still held by the PoolManager. Added to the position's value.
* ``fee_collections_in_pool`` — fees paid out by each ``ModifyLiquidity``.
  Unlike V3, v4 has no ``tokensOwed``/``Collect``: every modification settles
  the position's accrued fees to the owner in the same call, so each event is
  also a fee payment of ``liquidity_before × Δ feeGrowthInside``. Booked as a
  capital outflow (as for V3 ``Collect``), the fee then shows up as revenue
  through ``revenue = Δvalue − Σ inflow``.
"""

from __future__ import annotations

from dataclasses import dataclass

from ...domain.primes import Address, Chain
from ...extract import uniswap_v3 as v3
from ...extract import uniswap_v4 as v4


@dataclass(frozen=True, slots=True)
class V4PositionAmounts:
    token_id: int
    currency0: Address
    currency1: Address
    amount0: int
    amount1: int


@dataclass(frozen=True, slots=True)
class V4LiquidityFlow:
    """Signed token amounts for one ``ModifyLiquidity`` event (+ add / − remove)."""

    block_number: int
    token_id: int
    amount0: int
    amount1: int


class RPCUniswapV4PositionSource:
    """Reads v4 NFT positions for an owner in a target pool over JSON-RPC.

    ``position_manager`` / ``pool_manager`` default to the canonical Ethereum
    singletons; override per-chain for other deployments.
    """

    def __init__(
        self,
        position_manager_per_chain: dict[Chain, Address] | None = None,
        pool_manager_per_chain: dict[Chain, Address] | None = None,
    ) -> None:
        self._pm_overrides = position_manager_per_chain or {}
        self._poolmgr_overrides = pool_manager_per_chain or {}

    def _position_manager(self, chain: Chain) -> Address:
        return self._pm_overrides.get(chain, v4.POSITION_MANAGER_CANONICAL)

    def _pool_manager(self, chain: Chain) -> Address:
        return self._poolmgr_overrides.get(chain, v4.POOL_MANAGER_CANONICAL)

    def positions_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key: v4.V4PoolKey,
        block: int,
    ) -> list[V4PositionAmounts]:
        """Holdings for each owned ``token_id`` in ``pool_key`` at ``block``.

        Skips token ids that aren't minted, aren't owned by ``owner``, or
        belong to another pool. Returns ``[]`` if the pool is uninitialized at
        ``block`` (pre-deployment snapshot).
        """
        chain_e = Chain(chain)
        owner_a = Address(owner)
        pm = self._position_manager(chain_e)
        poolmgr = self._pool_manager(chain_e)
        pool_id = pool_key.pool_id()

        slot0 = v4.read_slot0(chain_e, poolmgr, pool_id, block)
        if slot0 is None:
            return []

        out: list[V4PositionAmounts] = []
        for tid in token_ids:
            pos = v4.read_position(
                chain_e, pm, tid, block,
                holder=owner_a, expected_pool_id=pool_id,
            )
            if pos is None:
                continue
            sqrt_a = v3.get_sqrt_ratio_at_tick(pos.tick_lower)
            sqrt_b = v3.get_sqrt_ratio_at_tick(pos.tick_upper)
            amount0, amount1 = v3.get_amounts_for_liquidity(
                slot0.sqrt_price_x96, sqrt_a, sqrt_b, pos.liquidity,
            )
            out.append(V4PositionAmounts(
                token_id=tid,
                currency0=pool_key.currency0,
                currency1=pool_key.currency1,
                amount0=amount0,
                amount1=amount1,
            ))
        return out

    def liquidity_flows_in_pool(
        self,
        chain: str,
        token_ids: list[int],
        pool_key: v4.V4PoolKey,
        from_block: int,
        to_block: int,
    ) -> list[V4LiquidityFlow]:
        """Signed capital flows from ``ModifyLiquidity`` events for the venue's
        token ids in ``(from_block, to_block]``.

        Each event's ``liquidityDelta`` is converted to token amounts at that
        block's pool price, so the resulting flows sum to the net capital
        added/removed over the period.
        """
        chain_e = Chain(chain)
        poolmgr = self._pool_manager(chain_e)
        pool_id = pool_key.pool_id()
        token_id_set = set(token_ids)

        # Scope events to our PositionManager (the on-chain position ``owner`` /
        # event ``sender``). ``salt`` (= token id) is only unique per owner, so
        # without this a colliding salt from another LP in the same pool would
        # be picked up by the ``token_id_set`` filter below. Uses the same
        # PositionManager the value path (``positions_in_pool``) resolves, so
        # the two paths stay consistent by construction.
        events = self._modify_liquidity_events(
            chain_e, poolmgr, pool_id, from_block, to_block,
        )
        out: list[V4LiquidityFlow] = []
        for ev in events:
            if ev.token_id not in token_id_set:
                continue
            slot0 = v4.read_slot0(chain_e, poolmgr, pool_id, ev.block_number)
            if slot0 is None:
                continue
            sqrt_a = v3.get_sqrt_ratio_at_tick(ev.tick_lower)
            sqrt_b = v3.get_sqrt_ratio_at_tick(ev.tick_upper)
            mag0, mag1 = v3.get_amounts_for_liquidity(
                slot0.sqrt_price_x96, sqrt_a, sqrt_b, abs(ev.liquidity_delta),
            )
            sign = 1 if ev.liquidity_delta > 0 else -1
            out.append(V4LiquidityFlow(
                block_number=ev.block_number,
                token_id=ev.token_id,
                amount0=sign * mag0,
                amount1=sign * mag1,
            ))
        return out

    def pool_sqrt_price(self, chain: str, pool_key: v4.V4PoolKey, block: int) -> int | None:
        """The pool's ``sqrtPriceX96`` at ``block`` (``None`` if uninitialized)."""
        chain_e = Chain(chain)
        slot0 = v4.read_slot0(chain_e, self._pool_manager(chain_e), pool_key.pool_id(), block)
        return None if slot0 is None else slot0.sqrt_price_x96

    def pending_fees_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key: v4.V4PoolKey,
        block: int,
    ) -> list[V4PositionAmounts]:
        """Uncollected fees per owned position at ``block`` (raw token units).

        Same ownership / pool filtering as ``positions_in_pool``; positions
        without liquidity have nothing pending and are omitted."""
        chain_e = Chain(chain)
        owner_a = Address(owner)
        pm = self._position_manager(chain_e)
        poolmgr = self._pool_manager(chain_e)
        pool_id = pool_key.pool_id()
        if v4.read_slot0(chain_e, poolmgr, pool_id, block) is None:
            return []
        out: list[V4PositionAmounts] = []
        for tid in token_ids:
            pos = v4.read_position(
                chain_e, pm, tid, block, holder=owner_a, expected_pool_id=pool_id,
            )
            if pos is None or pos.liquidity == 0:
                continue
            state = v4.read_position_fee_state(
                chain_e, poolmgr, pool_id, pm, tid, pos.tick_lower, pos.tick_upper, block,
            )
            if state.liquidity != pos.liquidity:
                raise ValueError(
                    f"V4 position {tid}: PoolManager liquidity {state.liquidity} != "
                    f"PositionManager liquidity {pos.liquidity} at block {block}"
                )
            inside = v4.read_fee_growth_inside(
                chain_e, poolmgr, pool_id, pos.tick_lower, pos.tick_upper, block,
            )
            out.append(V4PositionAmounts(
                token_id=tid,
                currency0=pool_key.currency0,
                currency1=pool_key.currency1,
                amount0=v4.fees_owed(state.liquidity, state.fee_growth_inside_0_last_x128, inside[0]),
                amount1=v4.fees_owed(state.liquidity, state.fee_growth_inside_1_last_x128, inside[1]),
            ))
        return out

    def fee_collections_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key: v4.V4PoolKey,
        from_block: int,
        to_block: int,
    ) -> list[V4LiquidityFlow]:
        """Fees paid to the owner by ``ModifyLiquidity`` in
        ``(from_block, to_block]`` — positive raw amounts, one row per
        (block, position).

        Fees = ``liquidity_before × (feeGrowthInsideLast_after −
        feeGrowthInsideLast_before)``, from the position's PoolManager state at
        ``block − 1`` and ``block``. Zero-delta modifications (a plain fee
        collect) are included: they pay fees too. Several modifications of one
        position in a block are settled together; that is exact unless a swap
        lands between them inside the block, so it is logged. Payouts are
        counted only while ``owner`` held the NFT (at ``block − 1``, so a
        withdrawal that also burns the NFT still counts)."""
        import logging
        chain_e = Chain(chain)
        pm = self._position_manager(chain_e)
        poolmgr = self._pool_manager(chain_e)
        pool_id = pool_key.pool_id()
        token_id_set = set(token_ids)
        groups: dict[tuple[int, int], list[v4.V4LiquidityEvent]] = {}
        for ev in self._modify_liquidity_events(
            chain_e, poolmgr, pool_id, from_block, to_block, keep_zero=True,
        ):
            if ev.token_id in token_id_set:
                groups.setdefault((ev.block_number, ev.token_id), []).append(ev)
        out: list[V4LiquidityFlow] = []
        owner_a = Address(owner)
        for (block, tid), evs in sorted(groups.items()):
            ticks = {(ev.tick_lower, ev.tick_upper) for ev in evs}
            if len(ticks) != 1:
                raise ValueError(f"V4 position {tid}: tick range changed within block {block}")
            lo, hi = ticks.pop()
            if len(evs) > 1:
                logging.getLogger(__name__).warning(
                    "V4 position %d modified %d times in block %d; fees settled "
                    "together at the opening liquidity.", tid, len(evs), block,
                )
            before, after = (
                v4.read_position_fee_state(chain_e, poolmgr, pool_id, pm, tid, lo, hi, b)
                for b in (block - 1, block)
            )
            delta = sum(ev.liquidity_delta for ev in evs)
            if before.liquidity + delta != after.liquidity:
                raise ValueError(
                    f"V4 position {tid}: liquidity checkpoint mismatch at block "
                    f"{block} ({before.liquidity} + {delta} != {after.liquidity})"
                )
            if before.liquidity == 0:
                continue  # nothing was earning: a mint (the NFT may not exist at block - 1)
            holder = v4.owner_of(chain_e, pm, tid, block - 1)
            if holder is None or holder.value != owner_a.value:
                continue
            fee0 = v4.fees_owed(before.liquidity, before.fee_growth_inside_0_last_x128,
                                after.fee_growth_inside_0_last_x128)
            fee1 = v4.fees_owed(before.liquidity, before.fee_growth_inside_1_last_x128,
                                after.fee_growth_inside_1_last_x128)
            if fee0 or fee1:
                out.append(V4LiquidityFlow(block_number=block, token_id=tid, amount0=fee0, amount1=fee1))
        return out

    def _modify_liquidity_events(
        self,
        chain_e: Chain,
        pool_manager: Address,
        pool_id: bytes,
        from_block: int,
        to_block: int,
        keep_zero: bool = False,
    ) -> list[v4.V4LiquidityEvent]:
        """Range scan for the pool's ``ModifyLiquidity`` events — the one
        piece of ``liquidity_flows_in_pool`` that hits ``eth_getLogs``.
        Overridden by ``DuneUniswapV4FlowsSource`` to scan via Dune instead
        (free-tier RPC providers cap/time-out on month-long log ranges)."""
        return v4.read_modify_liquidity_events(
            chain_e, pool_manager, pool_id, from_block + 1, to_block,
            sender=self._position_manager(chain_e), keep_zero=keep_zero,
        )


class DuneUniswapV4FlowsSource(RPCUniswapV4PositionSource):
    """RPC valuations + Dune event scan.

    Inherits ``positions_in_pool`` (point-in-time ``eth_call`` snapshots —
    fine on any provider) and overrides the ``ModifyLiquidity`` range scan
    with one cached Dune execution over ``evms.logs``. Mirrors
    ``DuneV3InflowSource`` — same split, same rationale: Alchemy free tier
    caps ``eth_getLogs`` at 10 blocks and drpc times out on the busy v4
    PoolManager, while the settlement month is a ~200K-block range.
    """

    def _modify_liquidity_events(
        self,
        chain_e: Chain,
        pool_manager: Address,
        pool_id: bytes,
        from_block: int,
        to_block: int,
        keep_zero: bool = False,
    ) -> list[v4.V4LiquidityEvent]:
        from ...extract._abi import pad_address
        from ...extract.dune import execute_query
        from ._paths import QUERIES_DIR

        sender = self._position_manager(chain_e)
        df = execute_query(
            QUERIES_DIR / "v4_liquidity_events.sql",
            params={
                "chain": chain_e.value,
                "pool_manager": pool_manager.value,  # bytes → 0x-prefixed text
                "topic0": v4.TOPIC_MODIFY_LIQUIDITY,
                "pool_id": "0x" + pool_id.hex(),
                "sender_padded": "0x" + pad_address(sender),
                "from_block": from_block,
            },
            pin_block=to_block,
        )
        if df.empty:
            return []
        events = []
        for _, row in df.iterrows():
            ev = v4.decode_modify_liquidity_log({
                "blockNumber": int(row["block_number"]),
                "transactionHash": row["tx_hash"],
                "logIndex": int(row["log_index"]),
                "data": row["data"],
            }, keep_zero=keep_zero)
            if ev is not None:
                events.append(ev)
        events.sort(key=lambda e: (e.block_number, e.log_index))
        return events


def default_v4_source(venue) -> RPCUniswapV4PositionSource:
    """The default v4 source for a venue when none is injected via Sources:
    Dune-backed event scans + RPC valuations, honoring the venue's
    ``nft_position_manager`` override. Single construction point — every
    caller (value, SDE-daily, and inflow paths) must build through here so
    the Dune/RPC split can't silently diverge per path.

    Falls back to the pure-RPC variant when ``DUNE_API_KEY`` is unset
    (mirrors the v3 gate in monthly_pnl) — that path needs a provider that
    survives month-long ``eth_getLogs``, but it keeps key-less environments
    with a capable paid node runnable instead of crashing mid-run.
    """
    import os
    overrides = (
        {venue.chain: venue.nft_position_manager}
        if venue.nft_position_manager is not None
        else None
    )
    if venue.event_source == "hypersync":
        from .hypersync_lp import HyperSyncV4PositionSource
        return HyperSyncV4PositionSource(position_manager_per_chain=overrides)
    cls = (
        DuneUniswapV4FlowsSource
        if os.environ.get("DUNE_API_KEY")
        else RPCUniswapV4PositionSource
    )
    return cls(position_manager_per_chain=overrides)
