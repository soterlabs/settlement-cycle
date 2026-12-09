"""Source protocols — the interface between Normalize and Extract.

Each Source implementation knows where to pull raw data from (Dune, subgraph,
RPC, mock) and conforms to one of these Protocols. Normalize-layer functions
type-hint with the Protocol, so the source is swappable behind config.

Protocol args use primitive types only (``bytes``, ``str``, ``int``, ``date``)
so source implementations don't need to import domain types.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

import pandas as pd


class IDebtSource(Protocol):
    """Daily cumulative ilk debt timeseries."""

    def debt_timeseries(self, ilk: bytes, start: date, pin_block: int) -> pd.DataFrame:
        """Returns DataFrame[block_date, daily_dart, cum_debt]."""
        ...


class IBalanceSource(Protocol):
    """Token balance flows for a holder + directed flows between two addresses."""

    def cumulative_balance_timeseries(
        self,
        chain: str,
        token: bytes,
        holder: bytes,
        start: date,
        pin_block: int,
        min_transfer_amount: Decimal = Decimal(0),
    ) -> pd.DataFrame:
        """Returns DataFrame[block_date, daily_net, cum_balance].

        ``min_transfer_amount`` is decimal-adjusted (human-readable units): any
        single transfer below this threshold is dropped before aggregation.
        Used by BUIDL-style venues to separate small daily yield-distribution
        mints from real capital deposits.
        """
        ...

    def directed_inflow_timeseries(
        self,
        chain: str,
        token: bytes,
        from_addr: bytes,
        to_addr: bytes,
        start: date,
        pin_block: int,
    ) -> pd.DataFrame:
        """Returns DataFrame[block_date, daily_inflow, cum_inflow]."""
        ...

    def inflow_by_counterparty(
        self,
        chain: str,
        token: bytes,
        holder: bytes,
        start: date,
        pin_block: int,
    ) -> pd.DataFrame:
        """Per-day per-counterparty signed flow at ``holder``.

        Returns DataFrame[block_date, counterparty, signed_amount]:
        ``counterparty`` is the other side of the transfer (``from`` for an
        inflow, ``to`` for an outflow); ``signed_amount`` is positive on
        inflow, negative on outflow.

        Used by Cat A source-tagged inflow tracking — the compute layer then
        classifies each row's counterparty against the prime's
        ``external_alm_sources`` allowlist (off-chain custodians sending
        realized yield) and nets every other counterparty as value-preserving
        capital flow.
        """
        ...


class ISSRSource(Protocol):
    """SSR rate boundaries via SP-BEAM file() calls on sUSDS."""

    def ssr_history(self, start: date, pin_block: int) -> pd.DataFrame:
        """Returns DataFrame[effective_date, ssr_apy]."""
        ...


class ISavingsV2DeployedSource(Protocol):
    """USD-equivalent depositor-sourced sUSDS held at the Spark Eth ALM at
    a given block (= the slice of S32's sUSDS reading that belongs to
    Savings V2 depositors via the PSM-routed spUSDC vault, NOT to
    Spark's debt-funded POL)."""

    def at_block(self, block: int) -> Decimal:
        """Return USD-equivalent depositor-sourced sUSDS at the given block."""
        ...


class IPositionBalanceSource(Protocol):
    """Snapshot ERC-20 balance at a specific block.

    For rebasing tokens (aTokens, spTokens) this returns the *rebased* nominal
    amount — interest already accrued, ready to multiply by underlying price.
    """

    def balance_at(self, chain: str, token: bytes, holder: bytes, block: int) -> int:
        """Returns raw on-chain balance (smallest unit, no decimal adjustment)."""
        ...


class IConvertToAssetsSource(Protocol):
    """ERC-4626 ``convertToAssets(shares)``. Used by Category B pricing."""

    def convert_to_assets(self, chain: str, vault: bytes, shares: int, block: int) -> int:
        """Returns raw underlying-asset amount for the given share quantity."""
        ...


class IPsm3Source(Protocol):
    """Spark PSM3 reads. PSM3 has a non-standard ABI: shares are internal
    accounting (no ERC-20 Transfer events) and the rate uses
    ``convertToAssetValue(uint256)`` returning the USDS-equivalent value
    directly (18 decimals). Both reads are pinned to a block.
    """

    def shares_of(self, chain: str, psm3: bytes, holder: bytes, block: int) -> int:
        """PSM3 ``shares(holder)`` — internal share balance."""
        ...

    def convert_to_asset_value(self, chain: str, psm3: bytes, num_shares: int, block: int) -> int:
        """PSM3 ``convertToAssetValue(numShares)`` — USDS-equivalent value
        (18-decimal raw integer)."""
        ...

    def susds_pps(self, chain: str, block: int) -> int:
        """USDS value of 1e18 sUSDS at ``block`` (18-decimal raw integer).

        Resolves via the Ethereum sUSDS ERC-4626 ``convertToAssets(1e18)``
        at the Ethereum block that corresponds to ``block``'s timestamp.
        Used to price L2 sUSDS holdings where the bridged ERC-20 has no
        local ``convertToAssets``.

        Block resolution uses end-of-day (23:59:59 UTC) of the date for
        ``block``. This is exact for SoM/EoM settlement blocks (which are
        pinned to end-of-day snapshots) but would introduce a small error
        (~hours of sUSDS accrual) for intra-day block queries. If sub-day
        accuracy is ever needed, pass the block's precise timestamp instead
        of collapsing it to end-of-day."""
        ...


class IBlockResolver(Protocol):
    """Resolve block numbers ↔ UTC dates.

    Used by ``compute_monthly_pnl`` to pin SoM and EoM blocks per chain, and
    to bucket per-event timeseries (e.g. V3 liquidity events) by date. A
    Protocol (rather than a direct call to ``extract.rpc``) so future
    implementations (subgraph, indexer cache) plug in via the same interface.
    """

    def block_at_or_before(self, chain: str, anchor_utc: datetime) -> int: ...

    def block_to_date(self, chain: str, block: int) -> date:
        """UTC calendar date of the given block."""
        ...


class INavOracleSource(Protocol):
    """Read NAV (USD price-per-token) for a Category-E venue at a specific block.

    Implementations exist per oracle kind (Chronicle, Redstone, Chainlink, Pyth,
    plus ``const_one`` for venues whose NAV is pinned to $1 by config).

    Sources raise on failure (e.g. allowlist revert); the ``get_unit_price``
    branch in ``normalize.prices`` catches and walks the venue's configured
    fallback chain (``nav_oracle.fallback`` in YAML).
    """

    def nav_at(
        self,
        chain: str,
        oracle_address: bytes | None,
        block: int,
    ) -> Decimal: ...


class IV3PositionSource(Protocol):
    """Enumerate Uniswap V3 NFT positions a holder owns in a target pool, plus
    track the liquidity flows in/out of those positions over a block range.

    Returns each position's raw redeemable amounts: liquidity-implied principal
    plus materialized ``tokensOwed`` plus pending fees from ``feeGrowthInside``
    deltas. Used by the Cat F (Uniswap V3) branch of ``get_position_value`` and
    by per-venue inflow tracking in ``compute_monthly_pnl``.
    """

    def positions_in_pool(
        self,
        chain: str,
        owner: bytes,
        pool: bytes,
        block: int,
    ) -> list:
        """Returns list[V3PositionAmounts] — sized 0 when the holder has no
        positions in the target pool."""
        ...

    def liquidity_events_in_pool(
        self,
        chain: str,
        owner: bytes,
        pool: bytes,
        from_block: int,
        to_block: int,
    ) -> list:
        """Returns list[V3LiquidityEvent] for every position in the target
        pool, across (from_block, to_block]. Signed amounts: ``+`` on
        ``IncreaseLiquidity``, ``-`` on ``DecreaseLiquidity``."""
        ...

    def fee_collections_in_pool(
        self,
        chain: str,
        owner: bytes,
        pool: bytes,
        from_block: int,
        to_block: int,
    ) -> list:
        """Returns list[V3FeeCollection] for every position in the target
        pool, across (from_block, to_block] — the FEE-ONLY portion of each
        NFPM ``Collect``. Unsigned; the caller applies the outflow sign.

        **Implementations must isolate fees with a running ``tokensOwed``
        accumulator, NOT by same-transaction pairing.** Walking the merged
        Collect/DecreaseLiquidity stream in (block, log_index) order:

            owed += decrease.amount
            fee   = max(0, collect.amount - owed)
            owed -= min(collect.amount, owed)

        A close can be split across transactions — ``DecreaseLiquidity``
        credits ``tokensOwed`` in one, the ``Collect`` lands in a later one.
        Same-transaction pairing finds no principal for that ``Collect`` and
        passes the entire withdrawal through as fee. In Grove's AUSD/USDC
        pool that is $72,470,310.97 of gross collections against $67,941.11
        of real fees, so the error is the size of the principal.

        The balance starts at zero, not at the position's ``tokensOwed`` at
        ``from_block``: anything owed at the boundary is inside ``value_som``
        with no offsetting event in this period, so collecting it must
        register as an outflow. See ``extract.uniswap_v3.read_fee_collections``
        for the reference implementation.

        Kept separate from ``liquidity_events_in_pool`` on purpose: the
        capital-movement guard in ``_uniswap_v3_inflow_timeseries`` keys off
        ``is_increase``, and a position close always emits a ``Collect``
        alongside its ``DecreaseLiquidity``. Folding fee events into the
        liquidity stream would let a genuinely unaccounted close satisfy the
        guard on the ``Collect`` alone."""
        ...


class IV4PositionSource(Protocol):
    """Read Uniswap V4 LP positions a holder owns in a target pool, plus the
    liquidity flows in/out of those positions over a block range.

    V4 is a singleton: the pool is identified by a ``V4PoolKey`` (not a pool
    address) and token ids are supplied explicitly (the v4 PositionManager is
    not enumerable). Used by the Cat F (Uniswap V4) branch of
    ``get_position_value`` and by per-venue inflow tracking.
    """

    def positions_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key,
        block: int,
    ) -> list:
        """Returns list[V4PositionAmounts] — sized 0 when none of ``token_ids``
        are owned by ``owner`` in the target pool at ``block``."""
        ...

    def liquidity_flows_in_pool(
        self,
        chain: str,
        token_ids: list[int],
        pool_key,
        from_block: int,
        to_block: int,
    ) -> list:
        """Returns list[V4LiquidityFlow] for the venue's token ids across
        (from_block, to_block]. Signed amounts: ``+`` add, ``−`` remove."""
        ...

    def pending_fees_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key,
        block: int,
    ) -> list:
        """Returns list[V4PositionAmounts] of fees earned but not yet paid out,
        per owned position at ``block``. Optional: sources without it are
        valued on principal only."""
        ...

    def fee_collections_in_pool(
        self,
        chain: str,
        owner: bytes,
        token_ids: list[int],
        pool_key,
        from_block: int,
        to_block: int,
    ) -> list:
        """Returns list[V4LiquidityFlow] of fees paid out by each
        ``ModifyLiquidity`` across (from_block, to_block], as positive amounts.
        Optional, paired with ``pending_fees_in_pool``."""
        ...


class ICurvePoolSource(Protocol):
    """Read Curve stableswap pool state + Add/Remove liquidity events.

    Used by the Cat F (Curve LP) branch of ``get_position_value`` and by
    per-venue inflow tracking in ``compute_monthly_pnl``. The two methods are
    independent — value pricing only needs ``read_pool``.
    """

    def read_pool(self, chain: str, pool_address: bytes, block: int):
        """Returns a ``CurvePoolState``-shaped object (virtual_price_raw,
        total_supply, coins, balances)."""
        ...

    def liquidity_events_for_provider(
        self,
        chain: str,
        pool_address: bytes,
        provider: bytes,
        from_block: int,
        to_block: int,
    ) -> list:
        """Returns list[CurveLiquidityEvent] across (from_block, to_block].
        Used for the (currently dead) event-based Curve inflow path."""
        ...
