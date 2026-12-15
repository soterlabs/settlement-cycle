"""Shared Grove-fixture loader.

The consolidated runner ``scripts/run_grove_2026.py`` (Jan → May 2026)
builds its ``Sources`` from one of three captured-fixture sets,
depending on which month is being processed:

* ``grove_2026_03/`` — Jan / Feb / Mar 2026 (debt, balances, SSR, per-venue
  mint/burn + cum_balance, V3 events, NAV overrides, blocks_at_eod per chain).
* ``grove_2026_04/`` — April 2026 (same shape, captured at April month-end).
* ``grove_2026_05/`` — May 2026 (same shape, captured at May month-end).

The runner switches fixture dir between months. ``Sources`` is rebuilt per
month (cheap — pure-memory) so each call gets a fresh
``MockBalanceSource.cumulative_calls`` etc.

Live RPC primitives (position_balance, convert_to_assets, NAV oracles,
V3 NFT enumeration, Curve pool reads) come from the registry defaults —
they require ``ETH_RPC`` / ``BASE_RPC`` / ``AVALANCHE_C_RPC`` / ``PLUME_RPC``
env vars.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal as _D
from pathlib import Path
from typing import Any

import pandas as pd

from settle.compute import Sources
from settle.domain import Chain
from settle.domain.config import load_prime
from tests.fixtures.mock_sources import (
    MockBalanceSource,
    MockDebtSource,
    MockSSRSource,
)

USDS = bytes.fromhex("dc035d45d973e3ec169d2276ddab16f1e407384f")
SUSDS = bytes.fromhex("a3931d71877c0e7a3148cb7eb4463524fec27fbd")

_DECIMAL_COLS = (
    "daily_inflow", "cum_inflow",
    "daily_net", "cum_balance",
    "daily_dart", "cum_debt",
    "signed_amount",
    "ssr_apy",
)


def df_with_dates(rows: list[dict], date_col: str) -> pd.DataFrame:
    """Build a DataFrame from JSON-loaded fixture rows with type coercion.

    JSON deserializes numeric values as ``float``; downstream consumers expect
    ``Decimal`` (matching the live Dune source path which applies
    ``_to_decimal(str(v))``). Coerce known numeric columns so
    ``Decimal(str(some_float))`` later in the pipeline doesn't lose precision.
    """
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df[date_col] = pd.to_datetime(df[date_col]).dt.date
    for c in _DECIMAL_COLS:
        if c in df.columns:
            df[c] = df[c].apply(lambda v: _D(str(v)))
    return df


def load_grove_and_fixtures(repo: Path, fixture_dir: str = "grove_2026_03"):
    """Load the ``grove`` Prime + all block-resolver fixtures + the
    Dune-output bundle. ``fixture_dir`` selects the snapshot generation
    (``grove_2026_03`` for Q1 acceptance, ``grove_2026_04`` for April,
    etc.). Returns ``(grove, dune_outputs, blocks_by_chain)``.
    """
    grove = load_prime(repo / "config" / "grove.yaml")
    base = repo / "tests/fixtures" / fixture_dir
    fixtures = json.loads((base / "dune_outputs.json").read_text())
    blocks_by_chain = {
        "ethereum":    json.loads((base / "blocks_at_eod.json").read_text()),
        "base":        json.loads((base / "blocks_at_eod_base.json").read_text()),
        "avalanche_c": json.loads((base / "blocks_at_eod_avalanche.json").read_text()),
        "plume":       json.loads((base / "blocks_at_eod_plume.json").read_text()),
    }
    # Monad block resolver is optional — only the April fixture captures it.
    monad_path = base / "blocks_at_eod_monad.json"
    if monad_path.exists():
        blocks_by_chain["monad"] = json.loads(monad_path.read_text())
    return grove, fixtures, blocks_by_chain


def build_grove_sources(grove, fixtures: dict, blocks_by_chain: dict[str, Any]) -> Sources:
    """Assemble the Grove ``Sources`` bundle from captured fixtures.

    Builds a routed ``MockBalanceSource`` that dispatches per ``(token, holder)``
    or ``(token, from_addr, to_addr)`` based on the captured fixture keys, plus
    a Multi-chain ``DuneBlockResolver`` and a V3 source whose
    ``liquidity_events_in_pool`` returns the pre-fetched events filtered to the
    requested block range.

    NAV oracle overrides (for blocks where Chronicle hadn't yet started writing,
    e.g. STAC at Dec 31 2025) are wired via ``Sources.nav_oracle_resolver`` so
    the override is scoped to this Sources instance — no module-level mutation
    of the global registry.
    """
    debt_df    = df_with_dates(fixtures["debt"]["rows"], "block_date")
    sub_usds   = df_with_dates(fixtures["subproxy_usds"]["rows"], "block_date")
    sub_susds  = df_with_dates(fixtures["subproxy_susds"]["rows"], "block_date")
    alm_usds   = df_with_dates(fixtures["alm_usds"]["rows"], "block_date")
    ssr_df     = df_with_dates(fixtures["ssr"]["rows"], "effective_date")

    grove_sub = grove.subproxy[Chain.ETHEREUM].value
    grove_alm = grove.alm[Chain.ETHEREUM].value
    all_alm_values = {grove.alm[c].value for c in grove.chains}
    ZERO = b"\x00" * 20

    # Build per-venue fixture lookups keyed by token addresses.
    directed_inflow_fixtures: dict[tuple[bytes, bytes, bytes], pd.DataFrame] = {}
    for v in grove.venues:
        cat = v.pricing_category.value
        vid = v.id.lower()
        token = v.token.address.value
        alm = grove.alm[v.chain].value
        if cat == "C":
            # Venues dated after the captured months (E46, from 2026-12)
            # have no captures: no on-chain mints/burns in those months.
            optional = v.start_date is not None and v.start_date >= date(2026, 12, 1)
            mints = fixtures.get(f"atoken_{vid}_mints", {}) if optional else fixtures[f"atoken_{vid}_mints"]
            burns = fixtures.get(f"atoken_{vid}_burns", {}) if optional else fixtures[f"atoken_{vid}_burns"]
            directed_inflow_fixtures[(token, ZERO, alm)] = df_with_dates(
                mints.get("rows", []), "block_date",
            )
            directed_inflow_fixtures[(token, alm, ZERO)] = df_with_dates(
                burns.get("rows", []), "block_date",
            )
        elif cat == "B" and vid in ("e4", "e5", "e6", "e19", "e23", "e37"):
            # ``e37`` (Maple syrupUSDC, Cat B) — fixture absent in pre-May
            # captures since the position only appeared 2026-05-01. The
            # ``.get`` fallback returns an empty frame for those months,
            # which the Cat B closed-form classifier correctly treats as
            # "no on-chain mints/burns" → Δvalue between SoM/EoM=0.
            mints = fixtures.get(f"vault_{vid}_mints", {}).get("rows", [])
            burns = fixtures.get(f"vault_{vid}_burns", {}).get("rows", [])
            directed_inflow_fixtures[(token, ZERO, alm)] = df_with_dates(mints, "block_date")
            directed_inflow_fixtures[(token, alm, ZERO)] = df_with_dates(burns, "block_date")
            # share_burn_destinations legs (Maple queue / inter-prime
            # transfers). ``_shares_to_usd_inflow_timeseries`` queries BOTH
            # directions per destination; fixture keys are positional
            # (``vault_{vid}_queue{i}_out`` = ALM→dest, ``…_in`` = dest→ALM)
            # with ``_to``/``_from`` metadata checked against the YAML so a
            # reordered destination list can't silently swap the mappings.
            # Missing keys fall through to the mock's empty-frame default —
            # correct for months with no queue traffic (pre-July captures).
            for i, dest in enumerate(v.share_burn_destinations):
                for key, frm, to, meta in (
                    (f"vault_{vid}_queue{i}_out", alm, dest.value, "_to"),
                    (f"vault_{vid}_queue{i}_in", dest.value, alm, "_from"),
                ):
                    if key not in fixtures:
                        continue
                    fx_addr = fixtures[key].get(meta)
                    if fx_addr is not None:
                        fx_bytes = bytes.fromhex(fx_addr.removeprefix("0x")).rjust(20, b"\x00")
                        if fx_bytes != dest.value:
                            raise ValueError(
                                f"fixture {key!r} carries {meta}={fx_addr} but YAML "
                                f"share_burn_destinations[{i}]=0x{dest.value.hex()} "
                                f"for venue {v.id}. Re-capture or restore the "
                                "original YAML order."
                            )
                    directed_inflow_fixtures[(token, frm, to)] = df_with_dates(
                        fixtures[key]["rows"], "block_date",
                    )
        # Cash-distribution sources (e.g. Galaxy CLO USDC sweeps for E21,
        # Agora AUSD incentives for E38). ``cash_distributions`` queries
        # ``directed_inflow_timeseries`` keyed by (token, payer, ALM-on-
        # payer-chain). Each venue carries 1+ payer entries.
        #
        # Fixture keys (in lookup order):
        #   1. ``cash_dist_{vid}_p{i}``  — per-payer indexed (E38 multi-payer)
        #   2. ``cash_dist_{vid}``       — single-payer legacy (E21 Galaxy)
        #
        # Distributions may land on a different chain from the venue's home
        # chain (Galaxy E21 lives on Avalanche but pays USDC to the Eth ALM).
        for i, src in enumerate(v.cash_distributions):
            chain = src.chain if src.chain is not None else v.chain
            if chain not in grove.alm:
                continue
            fx_key_indexed = f"cash_dist_{vid}_p{i}"
            fx_key_legacy  = f"cash_dist_{vid}"
            if fx_key_indexed in fixtures:
                fx_key = fx_key_indexed
            elif fx_key_legacy in fixtures and len(v.cash_distributions) == 1:
                fx_key = fx_key_legacy
            else:
                continue
            # Defensive: assert the fixture's ``_from`` metadata matches the
            # YAML payer. Without this, reordering the ``cash_distributions``
            # list in the YAML silently swaps fixture-to-payer mappings —
            # the lookup-by-positional-index produces an empty frame for one
            # of the payers, dropping their revenue with no error.
            fx_from = fixtures[fx_key].get("_from")
            if fx_from is not None:
                fx_from_bytes = bytes.fromhex(fx_from.removeprefix("0x")).rjust(20, b"\x00")
                if fx_from_bytes != src.payer.value:
                    raise ValueError(
                        f"cash_dist fixture {fx_key!r} for venue {v.id} carries "
                        f"_from={fx_from} but YAML cash_distributions[{i}].payer="
                        f"0x{src.payer.value.hex()}. Re-capture the fixture or "
                        f"restore the original YAML order."
                    )
            directed_inflow_fixtures[(
                src.token.value, src.payer.value, grove.alm[chain].value,
            )] = df_with_dates(fixtures[fx_key]["rows"], "block_date")

        # display_only venue principal-out caps. The compute layer in
        # monthly_pnl looks up ``directed_inflow_timeseries(token, ALM,
        # holder_override)`` for each display-only venue to build the
        # paired_principal_cap series. Without the fixture, the cap is $0
        # and inflows from ``paired_source`` to the anchor get fully
        # reclassified as realized revenue (E14 April $6.5M phantom).
        #
        # Filter is (display_only AND holder_override AND has paired_with) —
        # not restricted to pricing_category="EOA" because the compute-side
        # wiring at monthly_pnl.py:~2204 iterates ALL display_only venues
        # regardless of category. A display_only venue with no paired_with
        # doesn't drive a cap and doesn't need this fixture.
        if (v.display_only and v.holder_override is not None
                and getattr(v, "paired_with", None) is not None):
            fx_key = f"eoa_outflow_{vid}"
            if fx_key in fixtures:
                alm = grove.alm[v.chain].value
                directed_inflow_fixtures[(
                    v.token.address.value, alm, v.holder_override.value,
                )] = df_with_dates(fixtures[fx_key]["rows"], "block_date")
            else:
                # Silent fallback to empty cap reproduces the original phantom
                # revenue at the anchor venue. Warn at load time so the
                # operator notices BEFORE inspecting suspect output numbers.
                import warnings as _warnings
                _warnings.warn(
                    f"grove_fixture_loader: display_only venue {v.id!r} on "
                    f"chain {v.chain.value!r} has no {fx_key!r} fixture — "
                    f"paired_principal_cap for its anchor will be $0, and "
                    f"inflows from its paired_source will be misclassified "
                    f"as realized revenue. Capture eoa_outflow_{vid} via "
                    f"_capture_dune_fixtures.py to fix.",
                    stacklevel=2,
                )

    # Keyed by ``(token, holder)`` so the lookup works for SDE venues with
    # ``holder_override`` (e.g. a future alt-holder Centrifuge vault). Keying
    # by token alone would silently fall through to the filtered fixture for
    # any SDE venue whose holder isn't the main per-chain ALM — regressing
    # the BUIDL filter fix.
    cum_balance_fixtures: dict[tuple[bytes, bytes], pd.DataFrame] = {}
    # Parallel dict for the UNFILTERED cum_balance series — captured with
    # ``min_transfer_amount=0`` so it includes sub-$1M yield-distribution
    # mints. Consumed by ``_sde_asset_value_timeseries`` (which always passes
    # ``min_transfer_amount=0`` to align with BA Labs's balanceOf-based
    # asset value). The default ``cum_balance_*`` fixtures stay filtered for
    # the Cat E inflow path where the filter is intentional (BUIDL yield
    # mints aren't capital subscriptions).
    cum_balance_raw_fixtures: dict[tuple[bytes, bytes], pd.DataFrame] = {}
    for v in grove.venues:
        if v.pricing_category.value not in ("A", "E"):
            continue
        # Resolve the effective holder for this venue. SDE venues without a
        # holder_override read against the main per-chain ALM.
        if v.chain not in grove.alm:
            continue
        _holder = (v.holder_override or grove.alm[v.chain]).value
        key = f"cum_balance_{v.id.lower()}"
        if key in fixtures:
            cum_balance_fixtures[(v.token.address.value, _holder)] = df_with_dates(
                fixtures[key]["rows"], "block_date",
            )
        raw_key = f"cum_balance_{v.id.lower()}_raw"
        if raw_key in fixtures:
            cum_balance_raw_fixtures[(v.token.address.value, _holder)] = df_with_dates(
                fixtures[raw_key]["rows"], "block_date",
            )

    # Per-(token, holder) inflow fixtures. Keying by ``token`` alone would
    # silently spill one venue's flow data into a different venue that
    # happens to share the token (e.g. E15 USDC at the main ALM and E32 USDC
    # at an alt-holder both use the USDC token address). Cat A venues whose
    # holder doesn't match a captured fixture get an empty frame — same
    # behaviour as a venue that isn't in the fixture at all.
    inflow_by_cp_fixtures: dict[tuple[bytes, bytes], pd.DataFrame] = {}
    for v in grove.venues:
        if v.pricing_category.value != "A":
            continue
        key = f"inflow_by_counterparty_{v.id.lower()}"
        if key in fixtures:
            df = df_with_dates(fixtures[key]["rows"], "block_date")
            if not df.empty:
                df["counterparty"] = df["counterparty"].apply(
                    lambda h: bytes.fromhex(h.removeprefix("0x")).rjust(20, b"\x00")
                )
            # Holder the fixture was captured against. Prefer the explicit
            # ``_holder`` metadata field; fall back to the venue's effective
            # holder (holder_override or main ALM) for older fixtures that
            # didn't record it.
            fx_holder_str = fixtures[key].get("_holder")
            if fx_holder_str:
                fx_holder = bytes.fromhex(
                    fx_holder_str.removeprefix("0x")
                ).rjust(20, b"\x00")
            else:
                fx_holder = (v.holder_override or grove.alm[v.chain]).value
            inflow_by_cp_fixtures[(v.token.address.value, fx_holder)] = df

    class _RoutedBalances(MockBalanceSource):
        def cumulative_balance_timeseries(
            self, chain, token, holder, start, pin_block, min_transfer_amount=None,
        ):
            self.cumulative_calls.append((chain, token, holder, start, pin_block, min_transfer_amount))
            if token == USDS  and holder == grove_sub:  return sub_usds
            if token == SUSDS and holder == grove_sub:  return sub_susds
            if token == USDS  and holder == grove_alm:  return alm_usds
            # When the caller explicitly requests the unfiltered series
            # (``min_transfer_amount=0``, used by ``_sde_asset_value_timeseries``)
            # prefer the ``_raw`` fixture if captured for this (token, holder).
            # Falls back to the default filtered series when no raw fixture
            # exists (e.g. JTRSY's default fixture is already raw — see
            # ``_capture_dune_fixtures.py``).
            if (
                min_transfer_amount is not None
                and min_transfer_amount == 0
                and (token, holder) in cum_balance_raw_fixtures
            ):
                return cum_balance_raw_fixtures[(token, holder)]
            if (token, holder) in cum_balance_fixtures:
                return cum_balance_fixtures[(token, holder)]
            return df_with_dates([], "block_date")

        def directed_inflow_timeseries(self, chain, token, from_addr, to_addr, start, pin_block):
            df = directed_inflow_fixtures.get((token, from_addr, to_addr))
            if df is not None:
                return df
            return pd.DataFrame({"block_date": [], "daily_inflow": [], "cum_inflow": []})

        def inflow_by_counterparty(self, chain, token, holder, start, pin_block):
            df = inflow_by_cp_fixtures.get((token, holder))
            if df is not None:
                return df
            return pd.DataFrame({"block_date": [], "counterparty": [], "signed_amount": []})

    # V3 events fixtures — decode once, dispatch per call by (owner, pool)
    # so multiple V3 fixtures (e.g. E12 at the main ALM and E30 at the alt-
    # holder, both in the same AUSD/USDC pool) coexist without spilling
    # into each other. Each fixture is scoped to the (owner, pool) it was
    # captured for; callers requesting an un-captured (owner, pool) get an
    # empty event list — same behaviour as a venue that isn't in the
    # fixture at all.
    from settle.extract.uniswap_v3 import _decode_liquidity_log
    from settle.normalize.sources.uniswap_v3 import RPCUniswapV3PositionSource

    def _addr_to_bytes(s: str) -> bytes:
        return bytes.fromhex(s.removeprefix("0x")).rjust(20, b"\x00")

    v3_events_by_scope: dict[tuple[bytes, bytes], list] = {}
    for key in fixtures:
        if not key.startswith("v3_liquidity_events_"):
            continue
        entry = fixtures[key]
        events = [
            _decode_liquidity_log({
                "blockNumber": hex(int(r["block_number"])),
                "transactionHash": r["tx_hash"],
                "logIndex": hex(int(r["log_index"])),
                "topics": [r["topic0"], r["topic1"]],
                "data": r["data"],
            })
            for r in entry["rows"]
        ]
        # ``_holder`` / ``_pool`` metadata identify the scope this fixture
        # was captured against. Fall back to (main ALM, ?) when missing for
        # backward-compatibility with the original e12 fixture format.
        owner_b = _addr_to_bytes(entry["_holder"]) if "_holder" in entry else grove_alm
        pool_b = _addr_to_bytes(entry["_pool"]) if "_pool" in entry else _addr_to_bytes(
            "0xbafead7c60ea473758ed6c6021505e8bbd7e8e5d"
        )
        v3_events_by_scope[(owner_b, pool_b)] = events

    class _V3Mixed(RPCUniswapV3PositionSource):
        def liquidity_events_in_pool(self, chain, owner, pool, from_block, to_block):
            events = v3_events_by_scope.get((owner, pool))
            if events is None:
                return []
            return [e for e in events if from_block < e.block_number <= to_block]

    from settle.normalize.sources.dune_block_resolver import (
        DuneBlockResolver, MultiChainBlockResolver,
    )
    resolver = MultiChainBlockResolver({
        chain: DuneBlockResolver(chain=chain, prefetched_rows=blocks["rows"])
        for chain, blocks in blocks_by_chain.items()
    })

    # NAV oracle overrides (e.g. STAC at Dec 31 2025 where Chronicle hadn't
    # started writing yet). Built as a Sources-scoped resolver so the override
    # doesn't leak into other tests / scripts running in the same process.
    nav_overrides: dict[tuple[bytes, int], _D] = {}
    for r in fixtures.get("nav_overrides", {}).get("rows", []):
        ora = bytes.fromhex(r["oracle"].removeprefix("0x")).rjust(20, b"\x00")
        nav_overrides[(ora, int(r["block"]))] = _D(r["nav"])

    nav_resolver = None
    if nav_overrides:
        from settle.normalize.sources.oracles import ChronicleNavSource
        from settle.normalize.registry import get_nav_oracle_source as _default_resolve

        class _NavWithOverride(ChronicleNavSource):
            def nav_at(self, chain, oracle_address, block):
                key = (oracle_address, block)
                if key in nav_overrides:
                    return nav_overrides[key]
                return super().nav_at(chain, oracle_address, block)

        def nav_resolver(kind: str):  # noqa: F811 — closure assignment
            if kind == "chronicle":
                return _NavWithOverride()
            return _default_resolve(kind)

    # Per-(token, holder) event-block lookup for Cat C aTokens — populated
    # from the captured ``atoken_{vid}_event_log`` fixtures (one row per
    # Transfer event, with block_number). The compute layer uses this
    # for sub-day-resolution segment boundaries.
    atoken_event_blocks_by_pair: dict[tuple[bytes, bytes], list[int]] = {}
    for v in grove.venues:
        if v.pricing_category.value != "C":
            continue
        vid = v.id.lower()
        key = f"atoken_{vid}_event_log"
        if key not in fixtures:
            continue
        entry = fixtures[key]
        rows = entry.get("rows", [])
        # Holder defaults to main ALM; honor explicit ``_holder`` if set.
        fx_holder_hex = entry.get("_holder")
        if fx_holder_hex:
            holder = bytes.fromhex(fx_holder_hex.removeprefix("0x"))
        else:
            holder = grove.alm[v.chain].value
        blocks = sorted({int(r["block_number"]) for r in rows})
        atoken_event_blocks_by_pair[(v.token.address.value, holder)] = blocks

    def _atoken_event_blocks_lookup(
        chain: str, token: bytes, holder: bytes, som: int, eom: int,
    ) -> list[int]:
        blocks = atoken_event_blocks_by_pair.get((token, holder), [])
        return [b for b in blocks if som < b <= eom]

    return Sources(
        debt=MockDebtSource(
            debt_df,
            # Multi-ilk (Diamond PAU): serve each ilk its own captured frame.
            # "debt" = legacy ALLOCATOR-BLOOM-A; "debt_grove_a" (July 2026+
            # captures) = ALLOCATOR-GROVE-A. Unknown ilks get an empty frame
            # (see MockDebtSource) so pre-PAU fixture sets stay correct.
            df_by_ilk={
                bytes.fromhex("414c4c4f4341544f522d424c4f4f4d2d41000000000000000000000000000000"): debt_df,
                **({bytes.fromhex("414c4c4f4341544f522d47524f56452d41000000000000000000000000000000"):
                        df_with_dates(fixtures["debt_grove_a"]["rows"], "block_date")}
                   if "debt_grove_a" in fixtures else {}),
            },
        ),
        balance=_RoutedBalances(),
        ssr=MockSSRSource(ssr_df),
        v3_position=_V3Mixed(),
        block_resolver=resolver,
        nav_oracle_resolver=nav_resolver,
        atoken_event_blocks=_atoken_event_blocks_lookup,
    )
