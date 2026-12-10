"""Reporting valuation/capital from the existing normalized chain sources.

This path never calls compute_monthly_pnl, writes settlement artifacts, or
accepts a reference statement as an input. An unavailable source is a gap.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, getcontext

from ...domain.config import load_prime_by_id
from ...domain.period import Month, Period
from ...domain.sde import load_sde_table
from ...extract import rpc
from ...extract.input_cache import revenue_input_scope
from ...normalize import positions
from ...normalize.async_vaults import async_capital_inflow_timeseries
from ...normalize.prices import get_unit_price
from ...normalize.redemption_settlements import redemption_settlements, restore_redemption_capital
from ...normalize.registry import (
    get_balance_source,
    get_block_resolver,
    get_position_balance_source,
)
from ...normalize.sources.hypersync_lp import HyperSyncV3PositionSource, HyperSyncV4PositionSource
from ..spark_onchain import Source, certified_boundary
from ..spark_reconciliation import aave_supply
from ..verification import canonical, digest
from .project import combine, known
from .required_source import RequiredSource


def collect(config, cutoff, evidence, progress=None):
    from .config import reporting_prime

    prime = reporting_prime(load_prime_by_id(config["prime"]), config)
    balance_source = get_balance_source("hypersync")
    resolver = get_block_resolver("hypersync")
    position_source = get_position_balance_source("rpc")
    pins = {}
    pin_errors = {}
    sde = load_sde_table()
    from .ownership import validate_table

    validate_table(config, sde)

    def pin(chain):
        saved = evidence["chains"].get(chain, {}).get("pins", {})
        return chain, {
            name: saved.get(name, {}).get("block")
            if saved.get(name)
            else certified_boundary(chain, day, 64)
            for name, day in [
                ("opening", cutoff.replace(day=1) - timedelta(days=1)),
                ("closing", cutoff),
            ]
        }

    venues = [
        v
        for v in prime.venues
        if v.reporting_view.enabled
        and v.id not in config.get("cash_venue_ids", [])
        and v.id not in config.get("noncash_venues", [])
        and (v.start_date is None or v.start_date <= cutoff)
    ]
    chains = {str(v.chain) for v in venues} | {
        str(distribution.chain or v.chain)
        for v in venues
        if v.id in config.get("distribution_income_venues", [])
        for distribution in v.cash_distributions
    }

    def safe_pin(chain):
        try:
            return pin(chain)
        except Exception as exc:
            pin_errors[chain] = type(exc).__name__
            return chain, None

    with ThreadPoolExecutor(max_workers=3) as pool:
        pins.update((ch, bounds) for ch, bounds in pool.map(safe_pin, sorted(chains)) if bounds)
    from ...domain.primes import Chain

    opening = {Chain(ch): values["opening"] for ch, values in pins.items()}
    closing = {Chain(ch): values["closing"] for ch, values in pins.items()}
    period = Period.from_month(Month(cutoff.year, cutoff.month), closing, as_of=cutoff)

    def one(v):
        getcontext().prec = 100
        start = end = None
        receipt_basis = False
        try:
            chain = str(v.chain)
            lo, hi = pins[chain]["opening"], pins[chain]["closing"]
            if v.id in config.get("distribution_only_venues", []):
                from .distributions import collect as distributions
                from .distributions import principal

                if not v.skip or v.id not in config.get("distribution_income_venues", []):
                    raise ValueError("Unreviewed distribution-only facility")
                facility = config.get("distribution_facility_cash", {}).get(v.id)
                start = principal(v, period.start - timedelta(days=1), facility)
                end = principal(v, cutoff, facility)
                refs = [config["revision"]]
                if facility:
                    refs.append(facility["source"])
                distribution = distributions(prime, v, period, pins, balance_source, config)
                result = dict(
                    opening=known(
                        start,
                        quality="estimate",
                        recognition="closing_balance",
                        refs=refs,
                    ),
                    closing=known(
                        end,
                        quality="estimate",
                        recognition="closing_balance",
                        refs=refs,
                    ),
                    capital=known(end - start, quality="estimate", refs=refs),
                    income=distribution,
                )
                result["evidence_hash"] = digest(result)
                return v.id, result
            owner = v.holder_override or prime.alm[v.chain]
            held_prime = replace(prime, alm={**prime.alm, v.chain: owner})
            source = Source(held_prime, period, opening)
            scope_reads = []
            if any(x["id"] == v.id for x in config.get("extra_reporting_venues", [])):
                for block in (lo, hi):
                    if source.code(chain, v.token.address.hex, block) == "0x":
                        continue
                    decimals = source.number(chain, v.token.address.hex, "decimals()", block)
                    if decimals != v.token.decimals:
                        raise ValueError("Reporting token decimals differ from chain")
                    scope_read = dict(block=block, decimals=decimals)
                    if str(v.pricing_category) == "B":
                        asset = source.number(chain, v.token.address.hex, "asset()", block)
                        if asset != int(v.underlying.address.hex, 16):
                            raise ValueError("Reporting vault underlying differs from chain")
                        scope_read["asset"] = f"0x{asset:040x}"
                    scope_reads.append(scope_read)

            def price(block):
                return get_unit_price(v, block, block_resolver=resolver)

            manager = {v.chain: v.nft_position_manager} if v.nft_position_manager else None
            v3_source = RequiredSource(
                HyperSyncV3PositionSource(nfpm_per_chain=manager)
                if manager
                else HyperSyncV3PositionSource()
            )
            v4_source = RequiredSource(
                HyperSyncV4PositionSource(position_manager_per_chain=manager)
                if manager
                else HyperSyncV4PositionSource()
            )

            def value(block):
                result = positions.get_position_value(
                    held_prime,
                    v,
                    block,
                    balance_source=position_source,
                    flow_source=balance_source,
                    v3_position_source=v3_source,
                    v4_position_source=v4_source,
                    block_resolver=resolver,
                )
                v3_source.require_success()
                v4_source.require_success()
                return result

            start, end = value(lo), value(hi)
            if any(not x.is_finite() or x < 0 for x in (start, end)):
                raise ValueError("Invalid native position valuation")
            category = str(v.pricing_category)
            quality = "supported"
            if category in {"C", "D"}:
                indexed_method = config.get("indexed_supply_methods", {}).get(v.id)
                if indexed_method == "aave_floor_block_mutations":
                    from .indexed_supply import collect as indexed_supply

                    proof = indexed_supply(source, v)
                elif indexed_method is not None:
                    raise ValueError("Unreviewed indexed supply method")
                else:
                    proof = aave_supply(source, v)
                if proof.get("status") != "available":
                    raise ValueError("Incomplete indexed supply reconstruction")
                income = Decimal(proof["value"])
                capital = end - start - income
                flows = []
            else:
                proof = {}
                curve_source = None
                if v.lp_kind == "uniswap_v4":
                    flow = positions._uniswap_v4_inflow_timeseries(
                        held_prime,
                        v,
                        lo,
                        hi,
                        source=v4_source,
                        block_to_date=lambda b: resolver.block_to_date(chain, b),
                    )
                elif v.lp_kind == "uniswap_v3":
                    flow = positions._uniswap_v3_inflow_timeseries(
                        held_prime,
                        v,
                        lo,
                        hi,
                        source=v3_source,
                        block_to_date=lambda b: resolver.block_to_date(chain, b),
                    )
                elif v.lp_kind == "curve_stableswap":
                    from ...domain.primes import Address
                    from ...normalize.sources.curve_pool import CurvePoolSource

                    curve_source = RequiredSource(CurvePoolSource())
                    if v.id in config.get("exact_curve_capital_venues", []):
                        from .curve_cash import collect as curve_cash

                        flow, proof["curve_liquidity_cash"] = curve_cash(
                            source, v, position_source, curve_source, config
                        )
                    else:
                        flow = positions._curve_lp_index_weighted_inflow(
                            held_prime,
                            v,
                            lo,
                            hi,
                            period_end_date=cutoff,
                            pool_source=curve_source,
                            lp_balance_at=lambda c, t, h, b: rpc.balance_of(
                                Chain(c), Address(t), Address(h), b
                            ),
                        )
                        quality = "estimate"
                elif category == "B":
                    if v.erc4626_cash_flows:
                        from ...normalize.erc4626_cash import cash_inflow_timeseries

                        flow = cash_inflow_timeseries(
                            held_prime,
                            v,
                            period,
                            opening_block=lo,
                            balance_at=position_source.balance_at,
                        )
                    else:
                        proof = strict_share_inventory(source, v, position_source)
                        flow = positions._shares_to_usd_inflow_timeseries(
                            held_prime,
                            v,
                            period,
                            balance_source=balance_source,
                            block_resolver=resolver,
                            price_at_block=price,
                            som_block=lo,
                            # Independently checked below; never synthesize missing capital.
                            balance_at=None,
                            period_only=True,
                        )
                        quality = "estimate"  # Existing daily NAV clock, disclosed explicitly.
                        if (
                            v.async_allocation is not None and v.async_allocation.kind == "maple"
                        ) or v.id in config.get("actual_deposit_cash_venues", []):
                            from .deposit_cash import correct as actual_deposit_cash

                            flow, proof["actual_deposit_cash"] = actual_deposit_cash(
                                source,
                                v,
                                flow,
                                resolver,
                                price,
                            )
                        from .share_sale_cash import correct as share_sale_cash

                        flow, sale_proof = share_sale_cash(source, v, flow, resolver, price, config)
                        if sale_proof is not None:
                            proof["share_sale_cash"] = sale_proof
                elif category == "E":
                    if v.centrifuge_vault is not None:
                        from .centrifuge_cash import collect as centrifuge_cash

                        flow, proof["centrifuge_cash"] = centrifuge_cash(
                            source, v, position_source, config
                        )
                    else:
                        flow = positions._rwa_inflow_timeseries(
                            held_prime,
                            v,
                            period,
                            balance_source=balance_source,
                            block_resolver=resolver,
                            nav_at_block=price,
                        )
                elif category == "A":
                    # Prove capture without the settlement path's synthetic
                    # residual. An idle stablecoin is not itself a yield source.
                    all_flows = positions._cat_a_all_capital_inflow_timeseries(
                        held_prime,
                        v,
                        period,
                        balance_source=balance_source,
                    )
                    observed = sum(
                        (
                            Decimal(str(r["daily_inflow"]))
                            for r in all_flows.to_dict("records")
                            if period.start <= r["block_date"] <= period.end
                        ),
                        Decimal(0),
                    )
                    if abs(observed - (end - start)) > Decimal(1) / 10**v.token.decimals:
                        raise ValueError(
                            "Stablecoin transfer history differs from boundary balances"
                        )
                    paired = any(x.paired_with == v.id and not x.skip for x in prime.venues)
                    if not v.external_yield_source and not paired:
                        from .allocation_receipts import correct as allocation_receipts

                        flow, receipt_proof = allocation_receipts(source, v, all_flows, config)
                        if receipt_proof is not None:
                            proof["allocation_receipts"] = receipt_proof
                            receipt_basis = True
                            quality = receipt_proof["quality"]
                        from .coin_cash import correct as coin_cash

                        flow, conversion_proof = coin_cash(source, v, flow, config)
                        if conversion_proof is not None:
                            proof["coin_cash_conversions"] = conversion_proof
                    else:
                        from ...compute.monthly_pnl import _build_paired_principal_caps

                        external = {
                            a.value
                            for a in prime.external_alm_sources.get(v.chain, [])
                            if period.start
                            >= prime.external_alm_source_start_dates.get(v.chain, {}).get(
                                a, prime.start_date
                            )
                        }
                        overrides = {
                            a.value: [
                                (x.date, x.amount, x.capital_amount)
                                for x in items
                                if not x.token or x.token == v.token.symbol
                            ]
                            for a, items in prime.principal_return_overrides.get(
                                v.chain, {}
                            ).items()
                        }
                        reversals = {
                            a.value: [(x.date, x.amount) for x in items]
                            for a, items in prime.yield_reversal_overrides.get(v.chain, {}).items()
                        }
                        ledger_entries = []
                        flow = positions._cat_a_capital_inflow_timeseries(
                            held_prime,
                            v,
                            period,
                            balance_source=balance_source,
                            external_sources=external,
                            principal_return_overrides=overrides,
                            yield_reversal_overrides=reversals,
                            paired_principal_caps=_build_paired_principal_caps(
                                held_prime, v, period, balance_source
                            )
                            or None,
                            income_ledger=ledger_entries,
                        )
                        proof["income_ledger"] = canonical(ledger_entries)
                        quality = "estimate"  # Receipt basis until a supported earning-period adapter applies.
                else:
                    raise ValueError(
                        "Venue requires an explicit reporting ownership/capital adapter"
                    )
                ledger = redemption_settlements(held_prime, v, period, track_pending=True)
                flow = restore_redemption_capital(flow, ledger)
                if v.async_allocation is not None or hasattr(ledger, "pending_daily"):
                    import pandas as pd

                    flow = async_capital_inflow_timeseries(
                        held_prime,
                        v,
                        period,
                        flow,
                        opening_block=lo,
                        block_resolver=resolver,
                        pending_redemptions=pd.DataFrame(ledger.pending_daily)
                        if hasattr(ledger, "pending_daily")
                        else None,
                        nav_at_block=price,
                    )
                flows = canonical(
                    [
                        r
                        for r in flow.to_dict("records")
                        if period.start <= r["block_date"] <= period.end
                    ]
                )
                v3_source.require_success()
                v4_source.require_success()
                if curve_source is not None:
                    curve_source.require_success()
                capital = sum((Decimal(str(r["daily_inflow"])) for r in flows), Decimal(0))
                income = end - start - capital
            gross_income = income
            sky_income = Decimal(0)
            entry = sde.overlaps_venue(prime.id, v.id, period.start, period.end)
            if entry is not None:
                if entry.kind == "fixed":
                    # No LP-leg guess: those need the separate pool attribution adapter.
                    if v.lp_kind is not None:
                        raise ValueError("LP SDE requires explicit leg attribution")
                    sky_income = income
                else:
                    from ...compute.monthly_pnl import _sde_asset_value_timeseries
                    from ...compute.prime_agent_revenue import _capped_sd_revenue_daily_resolved

                    daily = _sde_asset_value_timeseries(
                        held_prime,
                        v,
                        period,
                        balance_source=balance_source,
                        block_resolver=resolver,
                        nav_at_block=price,
                        cap_usd=entry.cap_usd,
                        start_date=entry.start_date,
                        burn_date=entry.burn_date,
                        usdc_settlement_date=entry.usdc_settlement_date,
                        end_date=entry.end_date,
                        in_flight_redemptions=entry.in_flight_redemptions,
                    )
                    from .sde_income import daily_basis

                    allocation_daily, allocation_rule = daily_basis(config, v, entry, daily)
                    sky_income, share = _capped_sd_revenue_daily_resolved(
                        allocation_daily, income, entry, period, end
                    )
                    proof["sky_daily_values"] = canonical(daily.to_dict("records"))
                    if allocation_rule is not None:
                        proof["sky_income_allocation_rule"] = allocation_rule
                        proof["sky_income_allocation_values"] = canonical(
                            allocation_daily.to_dict("records")
                        )
                    proof["sky_share"] = str(share)
                income -= sky_income
            proof["gross_income_usd"] = str(gross_income)
            proof["sky_income_usd"] = str(sky_income)
            refs = [f"{chain}:{lo}:{hi}:{v.id}"]
            result = dict(
                venue=v.id,
                label=v.label,
                chain=chain,
                holder=owner.hex,
                category=category,
                opening=known(start, recognition="closing_balance", refs=refs),
                closing=known(end, recognition="closing_balance", refs=refs),
                capital=known(capital, recognition="principal", quality=quality, refs=refs),
                income=known(
                    income,
                    recognition="receipt"
                    if category == "A" and (v.external_yield_source or paired or receipt_basis)
                    else "investment_return",
                    quality=quality,
                    refs=refs,
                ),
                evidence=dict(
                    opening_block=lo,
                    closing_block=hi,
                    flows=flows,
                    reconstruction=proof,
                    reporting_extension_scope=scope_reads,
                ),
            )
        except Exception as exc:
            cell = known(reason="Native position/capital input unavailable: " + type(exc).__name__)
            owned_income = cell
            ownership = sde.overlaps_venue(prime.id, v.id, period.start, period.end)
            if (
                ownership is not None
                and ownership.kind == "fixed"
                and ownership.is_active_on(period.start)
                and ownership.is_active_on(period.end)
                and v.lp_kind is None
            ):
                # All returns belong to Sky throughout this period. Missing
                # gross capital/stock data cannot create income for the prime.
                owned_income = known("0", refs=[digest(canonical(ownership))])
                owned_income["basis"] = "whole_period_fixed_sky_ownership_no_prime_income"
            result = dict(
                venue=v.id,
                label=v.label,
                chain=str(v.chain),
                category=str(v.pricing_category),
                opening=known(start, recognition="closing_balance"),
                closing=known(end, recognition="closing_balance"),
                capital=cell,
                income=owned_income,
            )
        if v.centrifuge_vault is not None:
            from .subscription_cash import collect as subscription_cash

            try:
                result["subscription_cash"] = subscription_cash(
                    source, v, pins[str(v.chain)]["closing"]
                )
            except Exception as exc:
                result["subscription_cash"] = known(
                    reason="Subscription cash input unavailable: " + type(exc).__name__,
                    recognition="closing_balance",
                )
        if v.id in config.get("distribution_income_venues", []):
            from .distributions import collect as distributions

            try:
                distribution = distributions(held_prime, v, period, pins, balance_source, config)
            except Exception as exc:
                distribution = known(
                    reason="Distribution evidence unavailable: " + type(exc).__name__
                )
            result["income"] = (
                distribution
                if result["income"].get("status") == "available"
                and Decimal(result["income"]["value"]) == 0
                else combine([result["income"], distribution])
            )
            result["distributions"] = distribution
        if str(v.pricing_category) in {"C", "D"}:
            try:
                if v.event_source != "hypersync":
                    raise ValueError(
                        "External reward reconstruction requires strict HyperSync evidence"
                    )
                reward_owner = v.holder_override or prime.alm[v.chain]
                reward_prime = replace(prime, alm={**prime.alm, v.chain: reward_owner})
                rewarded = positions._atoken_external_revenue_usd(reward_prime, v, period)
                result["external_rewards"] = known(
                    rewarded,
                    recognition="receipt",
                    refs=[
                        config["revision"],
                        f"{v.chain}:{period.start}:{period.end}:{v.id}:external-rewards",
                    ],
                )
                result["external_rewards"]["basis"] = (
                    "configured_off_pool_aToken_distributions_received_earning_period_not_reconstructed"
                )
            except Exception as exc:
                result["external_rewards"] = known(
                    reason="Native external reward evidence unavailable: " + type(exc).__name__
                )
        result["evidence_hash"] = digest(result)
        return v.id, result

    @revenue_input_scope
    def finalized_one(v, *, as_of):
        # ContextVars do not propagate into executor workers. Establish the
        # existing finalized PostgreSQL input policy inside each worker, rather
        # than accepting an old local-only contract-state cache entry.
        return one(v)

    def safe_finalized_one(v):
        try:
            key, result = finalized_one(v, as_of=cutoff)
        except Exception as exc:
            # A caught source exception cannot defeat the input scope's fatal
            # cache/finality check. Invalidate this venue, without exposing its
            # provider error or preventing independent venues from running.
            missing = known(reason="Finalized native evidence unavailable: " + type(exc).__name__)
            result = {k: missing for k in ("opening", "closing", "capital", "income")}
            if str(v.pricing_category) in {"C", "D"}:
                result["external_rewards"] = missing
            result["evidence_hash"] = digest(result)
            key = v.id
        if progress:
            progress(
                str(v.chain),
                "native-position:" + str(cutoff) + ":" + key + ":" + result["income"]["status"],
            )
        return key, result

    with ThreadPoolExecutor(max_workers=3) as pool:
        result = dict(pool.map(safe_finalized_one, venues))
    return dict(
        schema_version="native-reporting-positions.v1",
        prime=prime.id,
        cutoff=str(cutoff),
        configuration_revision=config["revision"],
        ownership_configuration_revision=digest(canonical(sde)),
        positions=result,
        missing_chains=pin_errors,
    )


def strict_share_inventory(source, venue, position_source):
    """Prove all holder share movements; reject missing logs and unknown transfers.

    This is deliberately separate from the settlement normalizer's historical
    synthetic-flow guard. Reporting must never invent a capital event to close
    a provider capture gap. Queue transfers are custody movements, not yield.
    """
    from ...extract.transfer_logs import TRANSFER_TOPIC0
    from ...normalize.sources.hypersync_balances import _addr_topic
    from ..spark_reconciliation import unique

    chain, token = str(venue.chain), venue.token.address
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who = _addr_topic(owner.value)
    zero = "0x" + "0" * 64
    queues = {_addr_topic(q.value) for q in venue.share_burn_destinations}
    rows = unique(
        source.logs(
            chain,
            [
                {"address": [token.hex], "topics": [[TRANSFER_TOPIC0], [who]]},
                {"address": [token.hex], "topics": [[TRANSFER_TOPIC0], [], [who]]},
            ],
        )
    )
    delta = 0
    for r in rows:
        if r.topic1 == r.topic2 == who:
            continue
        if r.topic2 == who and r.topic1 in {zero, *queues}:
            delta += int(r.data, 16)
        elif r.topic1 == who and r.topic2 in {zero, *queues}:
            delta -= int(r.data, 16)
        else:
            raise ValueError("Share transfer requires reviewed capital classification")

    def balance(block):
        return position_source.balance_at(chain, token.value, owner.value, block)

    opening = balance(source.opening_pins[chain])
    closing = balance(source.closing_pins[chain])
    if closing - opening != delta:
        raise ValueError("Share events do not reconcile boundary balances")
    return {
        "opening_shares_raw": str(opening),
        "closing_shares_raw": str(closing),
        "share_delta_raw": str(delta),
        "event_digest": digest(canonical(rows)),
    }
