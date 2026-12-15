"""Domain dataclasses — `Prime`, `Venue`, `Token`, `Address`.

These are immutable value objects. No I/O. Constructed by the config loader at the
top of every settlement run; consumed by Normalize and Compute.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Self

from .pricing import PricingCategory
from .subsidy import SubsidyConfig
from .venue_views import VenueView


class Chain(StrEnum):
    """Chains in scope. New chain → add here + RPC config."""

    ETHEREUM = "ethereum"
    BASE = "base"
    ARBITRUM = "arbitrum"
    OPTIMISM = "optimism"
    UNICHAIN = "unichain"
    AVALANCHE_C = "avalanche_c"
    PLUME = "plume"
    MONAD = "monad"
    ROBINHOOD = "robinhood"   # Robinhood Chain (Arbitrum-style L2, id 4663)
    PLASMA = "plasma"         # Plasma (stablecoin L1, id 9745)


@dataclass(frozen=True, slots=True)
class Address:
    """20-byte EVM address. Always lowercased; normalized via :meth:`from_str`."""

    value: bytes

    def __post_init__(self) -> None:
        if len(self.value) != 20:
            raise ValueError(f"Address must be 20 bytes; got {len(self.value)}")

    @classmethod
    def from_str(cls, s: str) -> Self:
        s = s.lower().removeprefix("0x")
        if len(s) != 40:
            raise ValueError(f"Address hex must be 40 chars; got {len(s)} ({s!r})")
        return cls(bytes.fromhex(s))

    @property
    def hex(self) -> str:
        return "0x" + self.value.hex()

    def __str__(self) -> str:
        return self.hex


@dataclass(frozen=True, slots=True)
class Token:
    """An ERC-20 token (or pseudo-token like native ETH = address 0x0)."""

    chain: Chain
    address: Address
    symbol: str
    decimals: int

    @classmethod
    def from_dict(cls, chain: Chain, d: dict) -> Self:
        return cls(
            chain=chain,
            address=Address.from_str(d["address"]),
            symbol=d["symbol"],
            decimals=int(d["decimals"]),
        )


@dataclass(frozen=True, slots=True)
class CashDistributionSource:
    """A specific (payer, token, chain) that distributes realized yield to the ALM.

    Used for venues where the position itself has no MtM revenue but the
    issuer periodically sweeps cash yield to the prime's ALM proxy — e.g.
    CLO tranches paying monthly USDC distributions.

    ``chain`` defaults to ``venue.chain`` when ``None``, but can be overridden
    when the yield distribution lands on a *different* chain from the position
    (e.g. GACLO-1 is an Avalanche token but Galaxy's USDC sweep targets the
    Ethereum ALM).
    """

    payer: Address    # address that sends the cash yield to the ALM
    token: Address    # ERC-20 token being distributed (e.g. USDC)
    chain: "Chain | None" = None  # chain of the distribution; defaults to venue.chain


@dataclass(frozen=True, slots=True)
class NavOracle:
    """Off-/on-chain NAV-feed config for a Category E venue.

    `kind` selects the reader implementation: ``chronicle``, ``chainlink``,
    ``redstone``, ``pyth``, or ``const_one`` (always returns $1.00, used when
    the issuer publishes yield via rewards rather than via NAV — e.g. BUIDL-I).

    ``oracle_chain`` defaults to ``venue.chain`` but can be overridden when the
    same venue exists on multiple chains and the canonical NAV oracle lives on
    only one (e.g., Centrifuge JTRSY/JAAA — the Chronicle feed is on Ethereum
    even though the tranche token is also issued on Avalanche). The compute
    layer translates the venue-chain block to the equivalent oracle-chain
    block via the block resolver before reading.
    """

    kind: str
    address: Address | None = None
    # ``underlying_decimals`` is required when ``kind == "erc4626"`` and ignored
    # by all other oracle kinds. It is the decimal count of the vault's
    # underlying asset (e.g. 6 for USDC, 18 for DAI/USDS) — the divisor applied
    # to the raw ``convertToAssets`` return value to produce a dollar NAV.
    # The share-token decimal count (the ``convertToAssets`` input exponent) is
    # taken from ``venue.token.decimals`` automatically, since for cross-chain
    # RWA vaults the share token on-chain IS the venue token.
    underlying_decimals: int | None = None
    fallback: str | None = None
    fallback_address: Address | None = None
    fallback_underlying_decimals: int | None = None
    fallback2: str | None = None
    fallback2_address: Address | None = None
    fallback2_underlying_decimals: int | None = None
    oracle_chain: "Chain | None" = None


@dataclass(frozen=True, slots=True)
class ChroniclePointsConfig:
    """Chronicle Points program config (Grove only today).

    20% of the base rate (SSR + 30bps, additive — the dash's formula) on
    the USDS balance of the Chronicle Farm (StakingRewards) contract,
    accrued daily and reported as a Demand-Side revenue component. See
    ``compute/chronicle_points.py`` and the source methodology at
    ``soterlabs/chronicle-points-dune-dash``.
    """

    enabled: bool
    farm: Address                     # Chronicle Farm (StakingRewards)


@dataclass(frozen=True, slots=True)
class GarConfig:
    """Governance Accessibility Rewards (Skybase only today).

    A Demand-Side primitive equal to ``share`` (1%) of the SAME month's
    consolidated Sky Net Revenue, read from the ``settlements/sky_total``
    artifact (whose SNR definition matches BA's "Net revenue" dashboard
    line). The month-N report carries month N's GAR; the cash is PAID at
    the MSC settling cycle N (executing in N+1 — July's GAR rides MSC#11
    in August). Reports carry the row for months in
    ``[from_month, until_month)`` — ``until_month`` is the first month
    WITHOUT GAR (None = open-ended).

    **Circularity (accrual months).** From ``accrual_from`` the month's
    SNR is itself built from that month's prime reports, so SNR ↔ GAR is
    a cycle. It is broken by FREEZING: the month's SNR is computed with
    the GAR that was in the demand side at freeze time (pinned in
    ``config/sky_total.yaml → msc_preview.<month>.<prime>.gar_in_dv``),
    then the report's GAR is set to ``share × frozen SNR`` and the SNR is
    NOT recomputed. Known and accepted by the operator (2026-08-07); the
    bootstrap order is documented in ``compute/gar.py``.
    """

    share: Decimal                    # e.g. Decimal("0.01")
    from_month: str                   # 'YYYY-MM' (validated/normalized at load)
    # Exclusive upper bound: the FIRST month that does NOT carry GAR. None =
    # open-ended. Set to '2026-08' when the MSC retired the primitive
    # (operator decision 2026-09) — Jan…Jul 2026 keep computing it so those
    # settled months stay reproducible, and nothing from August on earns it.
    until_month: str | None = None

    def __post_init__(self) -> None:
        # A range that ends at or before it starts silently disables the
        # primitive for EVERY month — a $0 revenue line with no error, which
        # is the failure mode this repo consistently refuses (cf.
        # ``compute._helpers.require_non_empty``). Validated here rather than
        # in ``load_prime`` so directly-constructed configs are covered too.
        if self.until_month is not None and self.until_month <= self.from_month:
            raise ValueError(
                f"GarConfig: until_month {self.until_month!r} must be after "
                f"from_month {self.from_month!r} — as written the program "
                "would never apply to any month."
            )


@dataclass(frozen=True, slots=True)
class NotionalScheduleEntry:
    """One step of a venue's off-chain notional-principal schedule.

    Used by ``Venue.notional_principal_usd`` for cash-distribution-only venues
    where the ALM's on-chain balance is $0 but Sky is charging interest on
    a real off-chain principal (loan, tri-party escrow, etc.).
    """
    start_date: date
    amount: Decimal


@dataclass(frozen=True)
class AsyncManager:
    address: Address
    kind: str
    implementations: tuple[Address, ...]


@dataclass(frozen=True)
class AsyncAllocation:
    kind: str
    managers: tuple[AsyncManager, ...] = ()

    @classmethod
    def from_dict(cls, value):
        if value is None:
            return None
        if not isinstance(value, dict) or set(value) - {'kind', 'managers'}:
            raise ValueError('Invalid async allocation configuration')
        kind = value.get('kind')
        if kind not in {'maple', 'ethena', 'issuer'}:
            raise ValueError('Unsupported async allocation kind')
        managers = []
        for row in value.get('managers', []):
            if (not isinstance(row, dict) or set(row) != {'address', 'kind', 'implementations'}
                    or row['kind'] != 'queue' or not row['implementations']):
                raise ValueError('Invalid async withdrawal manager')
            managers.append(AsyncManager(Address.from_str(row['address']), row['kind'],
                                         tuple(Address.from_str(a) for a in row['implementations'])))
        if (kind == 'maple') != bool(managers) or len({m.address for m in managers}) != len(managers):
            raise ValueError('Missing/duplicate/unexpected async managers')
        return cls(kind, tuple(managers))


@dataclass(frozen=True, slots=True)
class Venue:
    """One allocation venue for a prime — a position-bearing token, with pricing rules."""

    id: str                              # 'E1', 'V1', etc.
    chain: Chain
    token: Token                         # the venue token (aToken, vault share, LP, raw stable)
    pricing_category: PricingCategory
    underlying: Token | None = None      # for B/C/D/F where price chains via underlying
    label: str = ""                      # human-readable (e.g. 'Maple syrupUSDC')
    nav_oracle: NavOracle | None = None  # Category E NAV / non-stable S2 underlying USD price
    lp_kind: str | None = None           # Category F only: 'curve_stableswap' | 'uniswap_v3' | 'uniswap_v4'
    nft_position_manager: Address | None = None  # Category F (uniswap_v3 / uniswap_v4) — NFT PositionManager
    # Uniswap V4 only. V4 is a singleton (no per-pool contract): the pool is
    # identified by ``univ4_pool_key`` (→ poolId = keccak256(abi.encode(key)))
    # and the holder's positions are listed explicitly in ``univ4_token_ids``
    # because the v4 PositionManager is not ERC-721-enumerable. See
    # ``extract/uniswap_v4.py`` and ``normalize/sources/uniswap_v4.py``.
    univ4_pool_key: "UniV4PoolKey | None" = None
    univ4_token_ids: tuple[int, ...] = ()
    # When True, this venue's avg_value is excluded from the CoF allocation
    # denominator in post-hoc reporting (build_monthly_report). Two distinct
    # use cases share this flag:
    #   (a) idle-ALM positions (raw USDS/USDC at the ALM proxy — S31, S38,
    #       S44, S48, S52) that are already deducted from `utilized` via
    #       cum_alm_usds. Allocating CoF to them would produce equal-and-
    #       opposite P2S / P2G entries that both should be 0.
    #   (b) Savings V2 vaults (S56/S57/S59/S60) whose capital is depositor-
    #       funded (USDC/USDT/PYUSD held against pp-share liabilities) and
    #       was never drawn from the ilk — so Sky never funded it and Sky's
    #       CoF should not be split against it. These are NOT in
    #       cum_alm_usds; their "utilized deduction" is $0.
    # The grove-sheet renderer distinguishes the two by
    # ``pricing_category`` (S2 ⇒ Savings V2 depositor capital) to set the
    # correct ``deduction_avg`` and the right xlsx note text.
    cof_excluded: bool = False
    # When True, this venue's PnL columns (actual_revenue / revenue /
    # sd_revenue / profit_to_grove) are suppressed in per-venue display
    # surfaces — the settlement summary.md "## Per-venue" table and the
    # xlsx "Venues" tab. Positions (value_som / value_eom) are surfaced
    # separately so the BA Labs balance-sheet reconciliation isn't lost.
    # Set on the Spark Savings V2 vaults (S56/S57/S59/S60), which are
    # position-only (revenue $0 — the VSR depositor liability is outside
    # the MSC/ALM accounting boundary); a per-vault $0 PnL row would be
    # noise next to the real position values.
    hide_per_venue_pnl: bool = False
    # Per-venue minimum transfer threshold (USD-equivalent). Drops transfers
    # below this amount from the cumulative-balance pull so daily
    # yield-distribution mints (BUIDL-style) don't contaminate the
    # capital-inflow stream. Plumbed to
    # ``IBalanceSource.cumulative_balance_timeseries(min_transfer_amount=…)``.
    # ``None`` means no filter (default).
    min_transfer_amount_usd: Decimal | None = None
    # Off-chain administrative fee charged by the issuer on some capital
    # operations. Today used by BlackRock BUIDL-I (E10, Grove): the issuer
    # takes $15K per fee-charged operation, baked into the on-chain mint
    # amount at source.
    #
    # The compute layer detects fee-charged events by the "shaved-amount"
    # signature on each in-period row of ``inflow_timeseries``:
    #
    #   * Shaved (fee charged): ``49,985,000 + 15,000 = 50,000,000``  →
    #     divisible by $1M → counted as a fee event.
    #   * Clean (no fee):       ``50,000,000 + 15,000 = 50,015,000``  →
    #     NOT divisible by $1M → skipped.
    #
    # Detection is direction-agnostic via ``abs(daily_inflow)`` — works for
    # both subscriptions and redemptions when fee-charged. ``fee × n_events``
    # is subtracted from ``actual_revenue`` before the SDE split; for fixed-
    # SDE venues (BUIDL is) the fee flows entirely to Sky. The $1M rounding
    # constant lives in ``compute_venue_revenue`` and matches BlackRock's
    # institutional subscription denomination — re-validate if a future
    # venue adopts a different one.
    #
    # ``None`` means no fee. Setting this without a positive
    # ``min_transfer_amount_usd`` raises — the unfiltered daily yield mints
    # would corrupt the detection.
    fixed_fee_per_capital_event_usd: Decimal | None = None
    # Cat E only. Persistent exit-cost markdown, in basis points, applied to
    # every NAV read before the value and flow formulas consume it. This is a
    # venue-level policy input rather than an oracle kind because the oracle
    # may still be authoritative for the gross NAV; the haircut represents a
    # separate contractual realization cost (BUIDL redemption fee: 5 bps).
    # ``None`` means no haircut. Values must satisfy 0 <= bps < 10_000.
    nav_haircut_bps: Decimal | None = None
    # Optional calendar activation for ``nav_haircut_bps``. Valuations before
    # this date retain gross NAV; valuations on/after it use the haircut. This
    # makes a methodology transition visible in the activation month's P&L
    # and keeps frozen historical reports reproducible.
    nav_haircut_effective_date: date | None = None
    # DEPRECATED 2026-05-02 — superseded by ``config/sky_direct_exposures.yaml``
    # (loaded as ``SDETable`` in ``compute.monthly_pnl``). Retained as a YAML
    # sink for legacy configs but ignored by compute. Will be removed once
    # all {prime}.yaml files have dropped the field.
    sky_direct: bool = False
    # Override for the address that holds this venue's tokens. Default None
    # means use ``prime.alm[venue.chain]`` (the standard case). Set to a
    # specific contract address for venues like Spark Savings V2 vaults
    # where the prime's ALM does NOT custody the position; instead the
    # vault contract custodies underlying tokens on behalf of retail
    # depositors and the prime earns the yield spread.
    holder_override: Address | None = None
    # Skip flag: when True, the venue is excluded from compute (no value, no
    # revenue, no inflow tracking). Use for venues whose underlying is too
    # volatile or whose oracle isn't trustworthy to include in MSC. The venue
    # stays in YAML for documentation and historical reproducibility.
    skip: bool = False
    # S2 (Spark Savings V2) venues only — how the position-only
    # ``totalAssets`` SoM/EoM reads are sourced:
    #   'rpc'                  — archive ``totalAssets()`` eth_call (default)
    #   'hypersync_underlying' — Σ(underlying Transfer to/from the vault)
    #     via HyperSync logs. For chains with NO public archive RPC
    #     (Robinhood: the official endpoint keeps only minutes of state).
    #     Exact for the vault's underlying balance (verified == balanceOf);
    #     understates totalAssets by the deployed ``assetsOutstanding``
    #     slice (spUSDG 2026-08-03: $6.7K on $23.8M, 0.03%) — acceptable
    #     for a position-only reporting row, revisit if deployment ramps.
    total_assets_source: str = "rpc"
    # Realized cash yield streams paid directly to the ALM by a known payer —
    # e.g. monthly USDC distributions from CLO issuers. The compute layer sums
    # actual on-chain transfers and records the total as ``actual_revenue_override``
    # (prime-only; no sky-revenue or capital-inflow effect).
    cash_distributions: "list[CashDistributionSource]" = field(default_factory=list)
    # Addresses through which the venue's off-chain PRINCIPAL moves, when that
    # is not the same address that pays the yield. Consumed only by
    # scripts/scan_notional_changes.py, which otherwise derives its watch-list
    # from ``cash_distributions`` payers alone — and so is structurally blind
    # to a repayment that returns via a relay. Grove E42: yield arrives from
    # 0xba79473a…, principal moved through 0x3E23311f…, so a repayment would
    # have printed "No significant principal flows detected" and exited 0.
    notional_counterparties: "list[Address]" = field(default_factory=list)
    # Curve pool USDS-idle tracking. When set, the compute layer reads the
    # prime's proportional share of the named coin's reserve daily (via RPC
    # ``read_pool`` + ``balanceOf`` + optionally ``convertToAssets`` for 4626
    # underlyings) and subtracts it from ``utilized`` in ``compute_sky_revenue``
    # (prime-settlement-methodology Step 2 — idle USDS in AMM pools).
    # Only meaningful for ``lp_kind=curve_stableswap`` venues.
    curve_idle_usds: CurveIdleUsdsConfig | None = None
    # Lending pool idle underlying tracking. When True, the compute layer
    # reads the prime's proportional share of the unborrowed underlying sitting
    # in the lending pool contract daily via:
    #   prime_idle = (balanceOf(alm, spToken) / totalSupply(spToken))
    #              × balanceOf(spToken_contract, underlying)
    # and subtracts the USDS-equivalent from ``utilized``
    # (prime-settlement-methodology Step 2 — idle underlying in lending pools).
    # The underlying must be a par-stable (USDS, DAI, USDC at $1).
    # Only meaningful for Cat C/D (Aave aToken / SparkLend spToken) venues.
    lending_idle_usds: bool = False
    # Sky Savings Token flag. When True, the venue token is the Sky Savings
    # vault (sUSDS or a per-chain canonical wrapper) and its revenue treatment
    # differs from normal Cat B:
    #   prime_revenue = 0  (SSR accrues via share price; no additional credit)
    #   sky_revenue_reduction = value_som × 30bps_daily × n_days  (spread
    #     deducted from Sky Revenue, surfaced as susds_spread_reimbursement)
    # The SSR appreciation is NOT Prime Revenue — the prime already receives
    # SSR through the sUSDS share price, so also crediting it in the settlement
    # model would double-count (total = 2×SSR − BR > 0, overcrediting ~3.7%/yr).
    # Economic intent: prime cost = SSR × V, Sky net = SSR × V.
    # Applies to all direct sUSDS holdings regardless of chain or venue type
    # (raw ALM, LP token, etc.). Set explicitly in the prime YAML config.
    # See docs/METHODOLOGY.md §1 special-case and docs/RULES.md Rule 5.
    sky_savings_token: bool = False
    # When True, subtract the daily Savings V2 deployed_amount from this
    # venue's USD value (value_som, value_eom, tw_avg). Used for S32
    # (sUSDS raw / POL at Spark ETH ALM) where the ALM's sUSDS balance
    # includes shares deployed into Savings V2 that are not truly held
    # at the ALM proxy. Requires sky_savings_token: true.
    deduct_savings_v2_deployed: bool = False
    # When True (and sky_savings_token is also True), the 30 bps spread
    # reimbursement is NOT deducted from Sky Revenue in this settlement report.
    # Use when the spread is accounted for elsewhere — specifically when the
    # sUSDS held here is collateralising demand-side deposits (e.g. Spark
    # Savings / Savings V2 on Ethereum), and the reimbursement will be applied
    # as part of Demand Side Distribution Rewards rather than Supply Side PnL.
    # Sky still charges full BR on utilized; prime_revenue remains 0.
    demand_side_spread: bool = False
    # Additional addresses to treat as "burn destinations" when classifying
    # share Transfers for Cat B inflow accounting. ERC-4626 vaults with a
    # withdrawal-queue pattern (Maple PoolV2 etc.) Transfer the user's
    # shares to a queue contract before the actual share burn happens
    # in-tx — without this list the inflow classifier sees only the gross
    # deposit (Transfer from 0x0 → ALM) and misses the redemption
    # (Transfer from ALM → queue), producing a phantom loss equal to the
    # gross redeem amount. See Q-S26 in QUESTIONS.md for the Maple case
    # (Spark Apr 2026: ~$400M of phantom loss on S14/S15).
    share_burn_destinations: list[Address] = field(default_factory=list)
    # ERC-4626 vault contract address for Centrifuge (and similar) venues where
    # the ALM deposits / withdraws via a vault rather than secondary-market
    # transfers.  When set, the Cat E inflow path uses ``Deposit`` /
    # ``Withdraw`` event ``assets`` amounts (exact USDC in/out) instead of
    # ``net_token_balance × NAV``.  This matches the external-party cash-flow
    # methodology and keeps capital inflows free of intra-day NAV noise.
    #
    # Revenue = EOM − SOM − inflow correctly captures yield accrual as the
    # residual — no separate yield calculation is needed.
    #
    # Sanity check: the pipeline verifies that the share balance implied by the
    # events (SOM shares + Σdeposit_shares − Σwithdraw_shares) matches the
    # actual on-chain EOM balance.  A mismatch signals share movements not
    # emitted as Deposit/Withdraw (e.g. direct ERC-20 transfers), and a warning
    # is logged.
    centrifuge_vault: "Address | None" = None
    # Synchronous ERC-4626 capital from exact Deposit/Withdraw asset amounts.
    # Explicit opt-in: requires matched holder share burns/mints and cash legs.
    erc4626_cash_flows: bool = False
    async_allocation: AsyncAllocation | None = None
    # Category EOA only — pairing config for the "principal-out / return-in"
    # roundtrip pattern (see PricingCategory.EOA docstring).
    #
    # ``paired_with`` is the venue id of the *anchor* venue where the return
    # asset lands at the ALM proxy (typically a Cat B / Cat E venue tracking
    # the returned asset). ``paired_source`` is the address that, when seen
    # as the *sender* of a credit to the anchor venue's holder, triggers a
    # paired drain on this venue's balance.
    #
    # Together they implement:
    #   balance(this) = Σ(ALM→holder outflows in venue.token)
    #                 − Σ(paired_source → anchor.holder inflows in anchor.token,
    #                     converted to venue.token units at par)
    #
    # Both fields are required for category EOA and ignored elsewhere.
    paired_with: str | None = None
    paired_source: Address | None = None
    # Legacy constructor flag, combined with settlement_view.enabled. False
    # excludes income, SDE value, CoF attribution and NAV from MSC. Reporting
    # API exposure is controlled independently by reporting_view.enabled.
    settlement_enabled: bool = True
    settlement_view: VenueView = field(default_factory=VenueView)
    reporting_view: VenueView = field(default_factory=VenueView)
    start_date: date | None = None  # do not resolve a reporting chain before launch
    display_only: bool = False  # legacy Python constructor alias (inverse)
    incentive: dict | None = None  # reporting-only issuer incentive program
    # Force all balance changes to be treated as capital inflow (revenue = 0).
    # Use for Cat A par-stable venues on chains without reliable transfer-event
    # data (e.g. Monad): the pipeline cannot distinguish capital movements from
    # yield, so we conservatively declare revenue = 0 and attribute the full
    # Δvalue to inflow. The venue still participates in CoF allocation via its
    # tw_avg_value_usd. Only valid on PricingCategory.PAR_STABLE venues.
    force_capital_inflow: bool = False
    # Declares that this Cat A par-stable venue receives realized yield from an
    # off-chain / external source (an ``external_alm_sources`` sender), e.g.
    # Spark S26 (Anchorage USDC sweeps) and S28 (PayPal/Paxos PYUSD rewards).
    # Default False: a par-stable holding earns NO yield by itself, so its
    # revenue is $0 by construction and the compute layer attributes the whole
    # Δvalue to capital (any residual is a transfer-capture artifact, never
    # yield — this is what fixed Spark S27 −$194,444 and Grove E13/E31/E32).
    # When True, the Cat A classifier runs and must reconcile the external
    # inflows; if it can't (empty counterparty log with in-period movement) it
    # raises a capture-gap error rather than silently zeroing real yield.
    # A future external source on a currently-idle venue MUST flip this to True.
    external_yield_source: bool = False
    # Cat E only. Price REDEMPTION flows (negative daily net) at the vault's
    # ``convertToAssets(shares)`` instead of ``shares x nav_oracle``.
    #
    # The NAV oracle and the vault's own share price are both live and
    # correct but disagree intra-period: the oracle accrues near-daily
    # (Chronicle ACRDX: 3-day maximum flat run through Aug 2026) while the
    # vault's ``convertToAssets`` steps irregularly (11-day flat run over the
    # same window). Redemptions settle at the VAULT price, so valuing them at
    # the oracle overstates the outflow and therefore revenue.
    #
    # Verified on Grove E22 (ACRDX), both 2026 exits, cash vs
    # ``convertToAssets(shares)`` at the flow block:
    #   2026-05-11  18,077,674.30 vs 18,077,674.283942  (diff $0.016)
    #   2026-08-10  12,263,706.47 vs 12,263,706.449767  (diff $0.020)
    # Booked at the oracle instead, those overstated revenue by $30,028.18
    # and $19,522.75. Operator ruled cash/shares authoritative (2026-09-02).
    #
    # Opt-in per venue on purpose: the identity is verified for ACRDX only.
    # Deposits are left on the oracle — not verified, and a deposit priced
    # off the counterparty's own contract is the weaker direction to guess.
    # Requires ``nav_oracle.fallback_address`` (the erc4626 vault).
    redemptions_priced_at_vault: bool = False
    # Off-chain notional principal used by the CoF allocation when on-chain
    # ``tw_avg_value_usd`` doesn't reflect the principal Sky is implicitly
    # charging interest on. Primary use case: cash-distribution-only venues
    # (e.g. Galaxy CLO E21, Anchorage tri-party S23 yield routing through S26)
    # where the ALM's on-chain balance is $0 but the funded USDS principal
    # ($50M loan, $150M tri-party) is still part of utilized.
    #
    # Two forms accepted in YAML:
    #
    #   notional_principal_usd: 50000000              # constant scalar
    #
    # OR (date-ranged schedule for time-varying notional, e.g. partial
    # repayments, drawdowns, term-end retirement):
    #
    #   notional_principal_usd:
    #     - start_date: '2025-12-19'  # initial disbursement
    #       amount: 50000000
    #     - start_date: '2026-06-16'  # loan termination
    #       amount: 0
    #
    # Each entry sets the notional from ``start_date`` onward (step function).
    # The compute layer computes a time-weighted average across the settlement
    # period; the sheet builder uses ``max(tw_avg_value_usd, tw_avg_notional_usd)``
    # as the effective avg for CoF allocation. For venues where on-chain value
    # tracks the real notional (the typical case), this field is None and the
    # effective avg = tw_avg_value_usd unchanged.
    notional_principal_usd: tuple[NotionalScheduleEntry, ...] | None = None

    event_source: str = "dune"          # per-venue event migration; explicit fixtures still win

    @property
    def settles(self) -> bool:
        return self.settlement_enabled and self.settlement_view.enabled and not self.display_only

    @property
    def requires_calculation(self) -> bool:
        return self.settles or self.reporting_view.enabled

    def __post_init__(self) -> None:
        if type(self.erc4626_cash_flows) is not bool:
            raise ValueError(f"Venue {self.id}: erc4626_cash_flows must be boolean")
        if self.erc4626_cash_flows and (
            self.pricing_category != PricingCategory.ERC4626_VAULT
            or self.event_source != "hypersync"
            or self.underlying is None
            or self.sky_savings_token
            or self.centrifuge_vault is not None
            or self.async_allocation is not None
            or self.share_burn_destinations
        ):
            raise ValueError(f"Venue {self.id}: cash flows require a synchronous HyperSync ERC4626 vault")
        self.settlement_view.validate("settlement")
        self.reporting_view.validate("reporting")
        if self.reporting_view.method == "loan_accrual" and (
            self.settlement_view.method != "alm_receipts" or not self.settles
        ):
            raise ValueError("loan_accrual requires attributed alm_receipts")
        if type(self.settlement_enabled) is not bool:
            raise ValueError(f"Venue {self.id}: settlement_enabled must be boolean")
        if self.pricing_category == PricingCategory.INCENTIVE:
            if self.settles or not self.incentive:
                raise ValueError(f"Venue {self.id}: incentives must be reporting-only with a program")
        elif self.incentive is not None:
            raise ValueError(f"Venue {self.id}: incentive requires pricing_category I")
        if self.nav_haircut_bps is not None:
            if self.pricing_category != PricingCategory.RWA_TRANCHE:
                raise ValueError(
                    f"Venue {self.id}: nav_haircut_bps is only valid on "
                    f"PricingCategory.RWA_TRANCHE (Cat E) venues (got "
                    f"{self.pricing_category.name})."
                )
            if not Decimal("0") <= self.nav_haircut_bps < Decimal("10000"):
                raise ValueError(
                    f"Venue {self.id}: nav_haircut_bps must satisfy "
                    f"0 <= bps < 10000 (got {self.nav_haircut_bps})."
                )
        elif self.nav_haircut_effective_date is not None:
            raise ValueError(
                f"Venue {self.id}: nav_haircut_effective_date requires "
                "nav_haircut_bps."
            )
        if (
            self.nav_haircut_effective_date is not None
            and self.nav_haircut_effective_date.day != 1
        ):
            raise ValueError(
                f"Venue {self.id}: nav_haircut_effective_date must be a "
                "month boundary."
            )
        # ``force_capital_inflow`` short-circuits the Cat A capital-inflow
        # path (see ``compute.monthly_pnl``). It synthesises inflow = Δvalue
        # so revenue collapses to 0, which is ONLY a defensible default for
        # par-stable venues — Cat B/C/D/E venues have legitimate yield in
        # the NAV/price/share that we must not silently zero. Reject misuse
        # at config-load time so a YAML typo can't silently lose revenue.
        if self.force_capital_inflow and self.pricing_category != PricingCategory.PAR_STABLE:
            raise ValueError(
                f"Venue {self.id}: force_capital_inflow is only valid on "
                f"PricingCategory.PAR_STABLE venues (got "
                f"{self.pricing_category.name}). The flag's revenue=0 "
                f"semantics only makes sense for par-stable positions on "
                f"chains without reliable transfer-event coverage."
            )
        # ``redemptions_priced_at_vault`` reprices Cat E outflows off the
        # vault's own ``convertToAssets``; it needs both a Cat E venue and a
        # vault address to read, and a YAML typo must not silently no-op
        # back to oracle pricing (that is the bug it exists to fix).
        if self.redemptions_priced_at_vault:
            if self.pricing_category != PricingCategory.RWA_TRANCHE:
                raise ValueError(
                    f"Venue {self.id}: redemptions_priced_at_vault is only "
                    f"valid on PricingCategory.RWA_TRANCHE (Cat E) venues "
                    f"(got {self.pricing_category.name})."
                )
            if self.nav_oracle is None or self.nav_oracle.fallback_address is None:
                raise ValueError(
                    f"Venue {self.id}: redemptions_priced_at_vault requires "
                    f"nav_oracle.fallback_address — the ERC-4626 vault whose "
                    f"convertToAssets redemptions settle at."
                )
            if self.nav_oracle.fallback_underlying_decimals is None:
                raise ValueError(
                    f"Venue {self.id}: redemptions_priced_at_vault requires "
                    f"nav_oracle.fallback_underlying_decimals — the vault's "
                    f"asset decimals. Defaulting it would misprice an "
                    f"18-decimal vault by 1e12."
                )
        # ``external_yield_source`` routes the venue into the Cat A
        # counterparty classifier (see ``compute.monthly_pnl``); it has no
        # meaning outside PAR_STABLE and a YAML typo must not silently no-op.
        if self.external_yield_source and self.pricing_category != PricingCategory.PAR_STABLE:
            raise ValueError(
                f"Venue {self.id}: external_yield_source is only valid on "
                f"PricingCategory.PAR_STABLE venues (got "
                f"{self.pricing_category.name}). Non-par venues recognise "
                f"yield through NAV/price/share pricing, not the Cat A "
                f"external-source classifier."
            )
        # Contradictory combination: force_capital_inflow would short-circuit
        # first and silently zero the revenue that external_yield_source
        # promises to classify (and to guard with a capture-gap error).
        if self.external_yield_source and self.force_capital_inflow:
            raise ValueError(
                f"Venue {self.id}: external_yield_source and "
                f"force_capital_inflow are mutually exclusive — "
                f"force_capital_inflow declares revenue=$0 with no transfer "
                f"data, external_yield_source declares classifiable external "
                f"yield; setting both would silently zero real yield."
            )


@dataclass(frozen=True, slots=True)
class CurveIdleUsdsConfig:
    """Per-venue config for tracking a specific coin inside a Curve LP pool.

    Two behaviours depending on ``sky_savings_token``:

    * **Par-stable coin** (``sky_savings_token=False``, e.g. USDS, USDC):
      prime's proportional share of the pool's coin reserve is computed daily
      and subtracted from ``utilized`` at face value ($1 per unit).

    * **sUSDS / Sky Savings Token** (``sky_savings_token=True``):
      The coin balance is NOT subtracted from ``utilized`` — the yield flows
      back to Sky via the borrow-rate charge. Instead the prime earns only the
      30 bps spread on its sUSDS-equivalent daily value, which is added to
      Prime Revenue. Requires ``convertToAssets`` to price sUSDS→USDS.

    ``sde_coin`` is optional and independent of the above. When set, the named
    coin's balance (par-stable, priced at $1/unit) is used as the SDE asset
    value for ``compute_sky_revenue`` utilisation exclusion, in place of the
    RWA NAV-oracle path. Use when the SDE exposure is a *different* coin from
    ``coin`` (e.g. S24: ``coin``=sUSDS for spread revenue, ``sde_coin``=USDT
    for the Sky Direct exposure). The coin must be in
    ``KNOWN_PAR_STABLES_ETHEREUM``.

    NOTE — mid-period SDE activation not yet pro-rated: if the SDE entry's
    ``start_date`` falls within a settlement month the SDE is either active for
    the full period (start_date ≤ period_start) or skipped entirely (start_date
    > period_start). Daily pro-rating within the first partial month has not
    been implemented. See ``config/sky_direct_exposures.yaml`` for the full
    caveat.
    """

    coin: Address          # address of the target coin in the Curve pool
    sky_savings_token: bool = False  # True → 30bps spread deducted from Sky Revenue; no utilized deduction
    sde_coin: "Address | None" = None  # par-stable coin that is the SDE exposure (optional)


@dataclass(frozen=True, slots=True)
class UniV4PoolKey:
    """A Uniswap V4 ``PoolKey``. ``currency0 < currency1`` (sorted), ``fee`` in
    hundredths of a bip, ``tick_spacing`` per pool, ``hooks`` = 0x0 for an
    unhooked pool. The poolId is ``keccak256(abi.encode(PoolKey))`` — computed
    in the extract layer (``extract.uniswap_v4.V4PoolKey.pool_id``)."""

    currency0: Address
    currency1: Address
    fee: int
    tick_spacing: int
    hooks: Address


class PsmKind(StrEnum):
    """How USDS-equivalent value at a PSM is computed.

    * ``erc4626_shares`` — Spark PSM3 pattern (Base / Arbitrum / Optimism /
      Unichain). PSM3 is custodial: the prime's ALM holds shares against a
      basket of USDC + USDS + sUSDS reserves. PSM3 has a non-standard ABI:
      shares are *internal accounting* (no ERC-20 Transfer events) and the
      rate uses ``convertToAssetValue(uint256)`` returning the USDS-equivalent
      value of N shares directly. We snapshot
      ``convertToAssetValue(shares(alm, b), b)`` at each day's EoD block,
      then decompose into per-leg values (USDC / USDS / sUSDS) for the
      methodology routing in PRD §17.11.

    History note: an earlier ``directed_flow`` kind was deprecated and
    removed (2026-05-11) after the on-chain mechanics for Sky's mainnet
    LITE-PSM stack (DssLitePsm + DaiUsds converter + USDC pocket EOA +
    UsdsPsmWrapper) were traced end-to-end. The mainnet stack is
    non-custodial — no per-prime balances accumulate at any contract or
    pocket; primes only transit through it as atomic swaps. There's
    nothing to "track" on mainnet that the venue/Cat-A paths don't
    already cover. See PRD §17.11.
    """

    ERC4626_SHARES = "erc4626_shares"


@dataclass(frozen=True, slots=True)
class PsmConfig:
    """Per-chain PSM configuration. Holdings are subtracted from ``utilized``
    in ``compute_sky_revenue`` so the prime is reimbursed BR on the parked
    capital (prime-settlement-methodology Step 2)."""

    kind: PsmKind
    address: Address
    # Currently unused — historical field from the deprecated ``directed_flow``
    # kind which tracked a specific token's flow in/out of a PSM. Retained as
    # an optional config slot in case a future PsmKind needs to name a
    # specific underlying token.
    token: Address | None = None
    event_source: str = "dune"


@dataclass(frozen=True, slots=True)
class PrincipalReturnOverride:
    """A single (date, amount)-matched transfer-event override used by the
    Cat A classifier. Two consumers, opposite directions:

    * ``Prime.principal_return_overrides`` — an INFLOW from an
      ``external_alm_sources`` address that should NOT be classified as
      yield (principal-return on a tri-party loan or similar).
    * ``Prime.yield_reversal_overrides`` — an OUTFLOW to an
      ``external_alm_sources`` address that returns over-received yield
      (reclassified capital → negative yield).

    Amounts are in whole USD units (par-stable assumption — same scaling
    as ``inflow_by_counterparty.signed_amount``). Matching tolerates ±$1
    of rounding noise.

    **Matching operates on DAY-NET amounts**: ``inflow_by_counterparty``
    aggregates flows per (date, counterparty) into a single net row, so
    an entry only matches when the registered amount equals the whole
    day's net flow for that counterparty (±$1). If the target transfer
    shares its day with other flows to/from the same address, the day-net
    differs from the transfer amount and the entry silently never
    matches — verify the day-net on-chain before registering. Also note:
    addresses are NOT validated against ``external_alm_sources`` at
    config-load time — an override registered for a non-external address
    silently never matches.
    """

    date: date
    amount: Decimal
    token: str = ""    # optional token-symbol filter for principal-return matching
    note: str = ""
    # None preserves legacy full-principal treatment of the actual matched row,
    # including its ±$1 matching tolerance. An explicit value splits the receipt.
    capital_amount: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.amount.is_finite() or self.amount < 0:
            raise ValueError("Override amount must be finite and nonnegative")
        if self.capital_amount is not None and (
            not self.capital_amount.is_finite()
            or not Decimal(0) <= self.capital_amount <= self.amount
        ):
            raise ValueError("capital_amount must be finite and between zero and amount")


@dataclass(frozen=True, slots=True)
class BasinIdleUsdsConfig:
    """Ethereum Basin cash exemption, capped at one allocator ilk's debt."""

    effective_from: date
    ilk: bytes
    holder: Address
    basins: tuple[Address, ...]

    def __post_init__(self) -> None:
        if len(self.ilk) != 32:
            raise ValueError("Basin idle ilk must be 32 bytes")
        if not self.basins or len(set(self.basins)) != len(self.basins):
            raise ValueError("Basin idle addresses must be nonempty and unique")
        if not any(self.holder.value) or any(not any(b.value) for b in self.basins):
            raise ValueError("Basin idle addresses must be nonzero")


@dataclass(frozen=True, slots=True)
class Prime:
    """A Sky prime agent — ilk, addresses per chain, allocation venues."""

    id: str                              # 'obex' | 'grove' | 'spark' | 'skybase' | …
    # 32-byte ilk identifier. ``None`` for agent-rate-only primes (Keel,
    # Skybase): no allocator ilk → no debt, no BR charge, no supply-side
    # venues — settlement reduces to the agent rate on subproxy treasury
    # holdings (``get_debt_timeseries`` returns an all-zero series).
    ilk_bytes32: bytes | None
    start_date: date                     # first frob date (calendar start)
    subproxy: dict[Chain, Address] = field(default_factory=dict)
    alm: dict[Chain, Address] = field(default_factory=dict)
    venues: list[Venue] = field(default_factory=list)
    # Per-chain PSM config. Each chain may have at most one PSM today; if a
    # future prime needs multiple, this becomes ``dict[Chain, list[PsmConfig]]``.
    psm: dict[Chain, PsmConfig] = field(default_factory=dict)
    # Addresses whose transfers TO the ALM count as Cat A revenue (off-chain
    # custodian distributions, e.g. Anchorage sending realized yield directly
    # to the ALM). Anything NOT in this list is treated as value-preserving
    # capital flow (PSM swap legs, venue contract allocations/withdrawals,
    # AllocatorBuffer top-ups, mint/burn). Empty by default — flag a counterparty
    # only after confirming it sends true off-chain yield, since misclassification
    # inflates revenue.
    external_alm_sources: dict[Chain, list[Address]] = field(default_factory=dict)
    # Capital-tracing-only earned receipts. Historical receipts can establish
    # opening funding without changing MSC revenue recognition in any period.
    capital_income_sources: dict[Chain, list[Address]] = field(default_factory=dict)
    # Optional month-boundary activation per external source. A source is
    # excluded from periods beginning before its activation date, preserving
    # frozen historical reports while allowing a separate settlement true-up.
    external_alm_source_start_dates: dict[
        Chain, dict[Address, date]
    ] = field(default_factory=dict)
    # Per-(chain, source) overrides for inflows that arrive from an external
    # ALM source but should NOT be counted as yield (e.g., a tri-party loan
    # principal correction or final principal return at maturity). The Cat A
    # classifier matches by (date, amount within $1) and reclassifies matching
    # inflows as capital.  See ``PrincipalReturnOverride`` and
    # ``_cat_a_capital_inflow_timeseries``.
    principal_return_overrides: dict[
        Chain, dict[Address, list["PrincipalReturnOverride"]]
    ] = field(default_factory=dict)
    # Mirror of ``principal_return_overrides`` for the OPPOSITE direction:
    # per-(chain, source) overrides for OUTFLOWS from the ALM to an external
    # ALM source that are a return of over-received yield (e.g. Spark
    # reimbursing Anchorage $5M on 2026-05-19 after the over-sized May 14
    # payment). The Cat A classifier matches by (date, |amount| within $1)
    # and reclassifies matching outflows as NEGATIVE yield (netting against
    # that source's inflows) instead of the default capital classification.
    # The directional default stays capital — principal disbursements to
    # escrows must never read as negative yield — so every reversal is an
    # explicit, auditable entry. Reuses the ``PrincipalReturnOverride``
    # dataclass (same (date, amount, token, note) shape and matching
    # semantics).
    yield_reversal_overrides: dict[
        Chain, dict[Address, list["PrincipalReturnOverride"]]
    ] = field(default_factory=dict)
    # Subsidised borrowing rate config. Default = disabled (legacy behavior:
    # full BR on utilized). When enabled, Sky charges subsidised rate on the
    # first ``cap_usd`` of utilized USDS; any excess at full BR.
    subsidy: SubsidyConfig = field(default_factory=lambda: SubsidyConfig(enabled=False))
    # Per-protocol source backend overrides, e.g. ``{"debt": "hypersync",
    # "balance": "hypersync"}``. Keys map to the registry's source families
    # (debt, balance, ssr, …); unspecified keys fall back to the registry
    # default (``dune``/``rpc``). This is the per-prime migration switch —
    # flip a prime onto HyperSync one key at a time. See registry.py.
    sources: dict[str, str] = field(default_factory=dict)
    # Additional allocator ilks whose debt is SUMMED with ``ilk_bytes32``'s
    # in ``get_debt_timeseries`` (each ilk rate-scaled with its OWN Vat
    # rate). First use: Grove's Diamond PAU compartment ALLOCATOR-GROVE-A
    # (July 2026), which runs alongside the legacy ALLOCATOR-BLOOM-A ilk
    # during the PAU migration. Only meaningful when ``ilk_bytes32`` is set.
    extra_ilks: tuple[bytes, ...] = ()
    basin_idle_usds: BasinIdleUsdsConfig | None = None
    # When set, ``compute_agent_rate`` accrues NOTHING before this date even
    # if the subproxy already holds balances — for primes whose treasury was
    # seeded before their allocation agreement became effective (Osero: 10M
    # USDS at the subproxy since 2026-03-30, agent rate payable only from
    # first allocation in July 2026 per Sky). ``None`` = accrue from balance
    # history alone (all other primes).
    agent_rate_start_date: date | None = None
    # Governance Accessibility Rewards (Skybase only today) — see GarConfig.
    gar: "GarConfig | None" = None
    # Chronicle Points program (Grove only today) — see ChroniclePointsConfig.
    # ``None`` = prime doesn't participate; no row rendered, $0 contribution.
    chronicle_points: "ChroniclePointsConfig | None" = None
    # First reporting date for newly introduced ALM chains.
    alm_start_dates: dict[Chain, date] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if set(self.alm_start_dates) - set(self.alm):
            raise ValueError("ALM start date requires a configured ALM address")
        if self.basin_idle_usds is not None:
            if self.basin_idle_usds.ilk not in (self.ilk_bytes32, *self.extra_ilks):
                raise ValueError("Basin idle ilk must belong to the prime")
        if self.ilk_bytes32 is not None and len(self.ilk_bytes32) != 32:
            raise ValueError(f"ilk_bytes32 must be 32 bytes; got {len(self.ilk_bytes32)}")
        if self.ilk_bytes32 is None and self.venues:
            raise ValueError(
                f"prime {self.id!r}: venues configured without an ilk_bytes32 — "
                "supply-side venues need ilk debt for the BR charge. Either add "
                "the allocator ilk or remove the venues (agent-rate-only prime)."
            )
        # A venue flagged external_yield_source needs at least one registered
        # external sender on its chain: with an empty allowlist the Cat A
        # classifier nets EVERY inflow to capital and the venue's real yield
        # silently becomes $0 — the exact failure the flag exists to prevent.
        for v in self.venues:
            if v.external_yield_source and not self.external_alm_sources.get(v.chain):
                raise ValueError(
                    f"prime {self.id!r}: venue {v.id} sets "
                    f"external_yield_source but external_alm_sources has no "
                    f"entry for chain {v.chain.value!r} — the classifier "
                    f"would treat every inflow as capital and silently zero "
                    f"the venue's yield. Register the external sender(s) or "
                    f"drop the flag."
                )
        for chain, starts in self.external_alm_source_start_dates.items():
            configured = set(self.external_alm_sources.get(chain, []))
            for address, start in starts.items():
                if address not in configured:
                    raise ValueError(
                        f"prime {self.id!r}: external source start date is set "
                        f"for {address.hex} on {chain.value}, but that address "
                        "is not in external_alm_sources."
                    )
                if start.day != 1:
                    raise ValueError(
                        f"prime {self.id!r}: external source {address.hex} "
                        f"start date {start} is not a month boundary."
                    )

    def external_sources_for_period(
        self, chain: Chain, period_start: date,
    ) -> list[Address]:
        """External ALM sources active for a monthly settlement period."""
        starts = self.external_alm_source_start_dates.get(chain, {})
        return [
            address
            for address in self.external_alm_sources.get(chain, [])
            if starts.get(address, period_start) <= period_start
        ]

    @property
    def chains(self) -> set[Chain]:
        return self.chains_at(date.max)

    def chains_at(self, cutoff: date) -> set[Chain]:
        return ({chain for chain in self.alm
                 if self.alm_start_dates.get(chain, date.min) <= cutoff}
                | set(self.subproxy.keys())
                | {v.chain for v in self.venues if not v.skip and v.requires_calculation
                   and (v.start_date is None or v.start_date <= cutoff)})
