"""Reproduction starts from observed stocks/flows, never target statement cells."""

from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.domain.config import load_prime_by_id
from settle.revenue.entity import native_positions as module
from settle.revenue.entity.build import income_rows
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.direct_dr import (
    PAYER,
    RECIPIENT,
    TOKEN,
    TX,
    allocate,
    calculate,
    weights,
)
from settle.revenue.entity.project import known
from settle.revenue.verification import digest


def test_skybase_incentives_include_usdt_usdc_and_net_returns_without_swaps():
    from settle.revenue.cash_flow.collector import TRANSFER
    from settle.revenue.entity.skybase_treasury import (
        DSM,
        INCENTIVE_PAYEES,
        REIMBURSEMENT,
        cash_classifications,
        incentive_flows,
    )

    c = load("skybase")
    payee = sorted(INCENTIVE_PAYEES)[0]
    usds = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
    usdc = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
    usdt = "0xdac17f958d2ee523a2206206994597c13d831ec7"

    def event(n, token, sender, recipient, units):
        return dict(
            address=token,
            topic0=TRANSFER,
            topic1="0x" + sender[2:].zfill(64),
            topic2="0x" + recipient[2:].zfill(64),
            data=hex(units),
            tx_hash="0x" + "a" * 64,
            log_index=n,
        )

    chain = dict(
        events=[
            event(1, usds, DSM, payee, 100 * 10**18),
            event(2, usdt, DSM, payee, 80 * 10**6),
            event(3, usdc, DSM, payee, 20 * 10**6),
            event(4, usdt, payee, DSM, 5 * 10**6),
            event(5, usds, REIMBURSEMENT, DSM, 10 * 10**18),
            event(6, usdt, DSM, "0x" + "1" * 40, 1000 * 10**6),
        ]
    )
    amount, legs = incentive_flows(chain, c)
    assert amount == 185
    assert len(legs) == 5
    proof = dict(capital_cash_events=[], incentive_events=legs)
    classified = cash_classifications(dict(evidence=proof, evidence_hash=digest(proof)))
    assert sum((x["amount"] for x in classified.values()), D(0)) == -185
    assert classified["ethereum:" + "0x" + "a" * 64 + ":2"]["amount"] == -80


def test_grove_robinhood_extension_cannot_change_canonical_settlement_scope():
    from dataclasses import replace

    from settle.revenue.entity.config import reporting_prime

    c = load("grove")
    original = load_prime_by_id("grove")
    reporting = reporting_prime(original, c)
    # MSC tracks E39/E45 as reporting-only; the typed extensions replace them.
    canonical = [v for v in original.venues if v.id not in {"E39", "E45"}]
    assert all(
        not v.settles and v.reporting_view.enabled
        for v in original.venues if v.id in {"E39", "E45"}
    )
    assert reporting.venues[: len(canonical)] == [
        replace(v, erc4626_cash_flows=True) if v.id in c["exact_cash_capital_venues"] else v
        for v in canonical
    ]
    assert [v.id for v in reporting.venues].count("E39") == 1
    assert all(
        not v.erc4626_cash_flows for v in original.venues if v.id in c["exact_cash_capital_venues"]
    )
    vault = next(v for v in reporting.venues if v.id == "E39")
    assert vault.id == "E39" and not vault.settles and vault.reporting_view.enabled
    assert vault.holder_override.hex == "0x29626c2d8ca49a51e4deceec5499e52983c42bd5"
    assert vault.erc4626_cash_flows
    currency = next(v for v in reporting.venues if v.id == "E45")
    assert str(currency.pricing_category) == "A" and not currency.settles
    assert currency.cash_distributions[0].payer.hex == "0x5b01773138f17b38d1987558e576fa193db71a00"
    assert not any(v.settles for v in load_prime_by_id("grove").venues if v.id in {"E39", "E45"})
    with pytest.raises(ValueError, match="reporting-only"):
        reporting_prime(
            replace(original, venues=[
                replace(v, settlement_enabled=True, settlement_view=replace(v.settlement_view, enabled=True))
                if v.id == "E39" else v for v in original.venues
            ]),
            c,
        )
    c["extra_reporting_venues"][0]["settlement"]["enabled"] = True
    with pytest.raises(ValueError, match="reporting-only"):
        reporting_prime(original, c)


@pytest.mark.parametrize("ids", [["E37"], ["E11"], ["missing"], ["E4", "E4"]])
def test_reporting_cash_capital_cannot_override_async_or_unknown_venues(ids):
    from settle.revenue.entity.config import reporting_prime

    c = load("grove")
    c["exact_cash_capital_venues"] = ids
    with pytest.raises(ValueError, match="cash-capital"):
        reporting_prime(load_prime_by_id("grove"), c)


@pytest.mark.parametrize("ids", [["E4"], ["missing"], ["E11", "E11"]])
def test_reporting_curve_capital_requires_unique_configured_stable_pools(ids):
    from settle.revenue.entity.config import reporting_prime

    c = load("grove")
    c["exact_curve_capital_venues"] = ids
    with pytest.raises(ValueError, match="Curve-capital"):
        reporting_prime(load_prime_by_id("grove"), c)


def fixture(monkeypatch, *, broken=False):
    p = load_prime_by_id("obex")
    monkeypatch.setattr(module, "load_prime_by_id", lambda prime: p)
    monkeypatch.setattr(
        module,
        "certified_boundary",
        lambda chain, day, margin: 10 if day.day == 31 and day.month == 12 else 20,
    )
    monkeypatch.setattr(module, "get_balance_source", lambda *a: NS())
    monkeypatch.setattr(module, "get_position_balance_source", lambda *a: NS())
    monkeypatch.setattr(module, "get_block_resolver", lambda *a: NS())
    monkeypatch.setattr(
        module.positions,
        "get_position_value",
        lambda prime, venue, block, **k: D(1000000 if block == 10 else 1500100),
    )
    monkeypatch.setattr(
        module, "strict_share_inventory", lambda *a: {"proof": "independent shares"}
    )
    from settle.revenue.entity import deposit_cash

    monkeypatch.setattr(deposit_cash, "correct", lambda s, v, f, *a: (f, {}))

    def flows(*a, **k):
        assert k["balance_at"] is None  # The synthetic capital guard is disabled.
        if broken:
            raise TimeoutError("provider configuration must not escape")
        return pd.DataFrame(
            [dict(block_date=date(2026, 1, 7), daily_inflow=D(500000), cum_inflow=D(500000))]
        )

    monkeypatch.setattr(module.positions, "_shares_to_usd_inflow_timeseries", flows)
    monkeypatch.setattr(module, "redemption_settlements", lambda *a, **k: None)
    monkeypatch.setattr(module, "restore_redemption_capital", lambda f, ledger: f)
    monkeypatch.setattr(module, "async_capital_inflow_timeseries", lambda *a, **k: a[3])
    return load("obex")


def test_native_income_excludes_principal_and_retains_proof(monkeypatch):
    c = fixture(monkeypatch)
    doc = module.collect(c, date(2026, 1, 31), {"chains": {}})
    fact = doc["positions"]["V1"]
    assert D(fact["income"]["value"]) == 100
    assert D(fact["capital"]["value"]) == 500000
    assert fact["income"]["quality"] == "estimate"
    assert fact["evidence"]["reconstruction"]["proof"] == "independent shares"
    assert fact["evidence_hash"] == digest({k: v for k, v in fact.items() if k != "evidence_hash"})


def test_cash_equivalent_still_earns_revenue_without_duplicate_allocation_asset(monkeypatch):
    c = fixture(monkeypatch)
    c["cash_equivalent_venue_ids"] = ["V1"]
    native = module.collect(c, date(2026, 1, 31), {"chains": {}})
    assert D(native["positions"]["V1"]["income"]["value"]) == 100

    from settle.revenue.entity.build import balance_rows, row

    rows = balance_rows(
        None,
        {},
        date(2026, 1, 31),
        [row("measured-cash", "Cash", known("1500100"))],
        c,
        known("0"),
        known("0"),
        {"V1": native["positions"]["V1"]["closing"]},
    )
    assert not any(r["id"] == "assets.venue.V1" for r in rows)
    assert next(r for r in rows if r["id"] == "assets.cash")["metric"]["value"] == "1500100"


def test_native_stock_supersedes_legacy_stock_and_does_not_hide_failed_reads(monkeypatch):
    from settle.revenue.entity.build import balance_rows, row

    c = fixture(monkeypatch)
    raw = {
        "venue_views": {
            "reporting": [
                dict(
                    venue_id="V1",
                    enabled=True,
                    status="available",
                    position_value_usd="999999",
                )
            ]
        }
    }
    for stock, expected in [(known("123"), "123"), (known(reason="Unavailable"), None)]:
        rows = balance_rows(
            raw,
            {},
            date(2026, 1, 31),
            [row("measured-cash", "Cash", known("0"))],
            c,
            known("0"),
            known("0"),
            {"V1": stock},
        )
        assert next(r for r in rows if r["id"] == "assets.venue.V1")["metric"]["value"] == expected


def test_missing_capital_keeps_closing_stock_but_never_manufactures_revenue(monkeypatch):
    c = fixture(monkeypatch, broken=True)
    fact = module.collect(c, date(2026, 1, 31), {"chains": {}})["positions"]["V1"]
    assert fact["income"]["status"] == "unavailable"
    assert fact["capital"]["value"] is None
    assert D(fact["closing"]["value"]) == 1500100
    assert fact["income"]["reason"].endswith("TimeoutError")
    assert "provider configuration" not in str(fact)


def test_missing_gross_capital_does_not_invent_prime_income_for_a_wholly_sky_owned_venue(
    monkeypatch,
):
    from settle.domain.sde import SDEEntry, SDETable

    c = fixture(monkeypatch, broken=True)
    entry = SDEEntry(
        prime_id="obex",
        venue_id="V1",
        chain="ethereum",
        kind="fixed",
        cap_usd=None,
        pattern=None,
        start_date=date(2025, 1, 1),
        end_date=None,
    )
    monkeypatch.setattr(module, "load_sde_table", lambda: SDETable((entry,)))
    fact = module.collect(c, date(2026, 1, 31), {"chains": {}})["positions"]["V1"]
    assert fact["income"]["value"] == "0"
    assert fact["income"]["basis"] == "whole_period_fixed_sky_ownership_no_prime_income"
    assert fact["capital"]["value"] is None
    assert D(fact["closing"]["value"]) == 1500100


def test_native_revenue_feeds_signed_statement_totals_not_closing_value(monkeypatch):
    c = fixture(monkeypatch)
    c.pop("monthly_income")
    c.pop("posted_demand")
    native = module.collect(c, date(2026, 1, 31), {"chains": {}})
    base = {
        "lines": [
            dict(id=k, label=k, values={"2026-01": known(v)})
            for k, v in [
                ("demand.agent_rate", "5"),
                ("demand.distribution_rewards", "0"),
                ("funding.sky.net", "80"),
                ("investment.maple_syrup_usdc", "999999"),
            ]
        ]
    }
    rows, _ = income_rows(
        base, date(2026, 1, 31), c, expenses("obex"), native_months={"2026-01": native}
    )
    metrics = {r["id"]: r["metric"] for r in rows}
    assert D(metrics["investment.maple_syrup_usdc"]["value"]) == 100
    assert D(metrics["statement.net_income"]["value"]) == 25
    assert sum(r["id"] == "investment.maple_syrup_usdc" for r in rows) == 1


@pytest.mark.parametrize("reward_failure", [False, True, "fatal"])
def test_native_off_pool_reward_is_added_once_and_never_zeros_a_failed_source(
    monkeypatch, reward_failure
):
    from dataclasses import replace

    from settle.domain.pricing import PricingCategory

    c = fixture(monkeypatch)
    p = load_prime_by_id("obex")
    venue = replace(
        p.venues[0],
        pricing_category=PricingCategory.AAVE_ATOKEN,
        async_allocation=None,
        share_burn_destinations=(),
    )
    p = replace(p, venues=[venue])
    monkeypatch.setattr(module, "load_prime_by_id", lambda key: p)
    monkeypatch.setattr(module, "aave_supply", lambda *a: dict(status="available", value="100"))

    def rewards(*args):
        from settle.extract.input_cache import current_scope

        assert current_scope() is not None
        if reward_failure == "fatal":
            from settle.extract.input_cache import InputCacheError, mark_fatal

            mark_fatal(InputCacheError("private provider configuration must not escape"))
            return D(50)
        if reward_failure:
            raise TimeoutError("private provider configuration must not escape")
        return D(50)

    monkeypatch.setattr(module.positions, "_atoken_external_revenue_usd", rewards)
    c["venues"][0]["pricing_category"] = "C"
    c.pop("monthly_income")
    c.pop("posted_demand")
    native = module.collect(c, date(2026, 1, 31), {"chains": {}})
    fact = native["positions"]["V1"]
    if reward_failure != "fatal":
        assert fact["income"]["value"] == "100"
    base = {
        "lines": [
            dict(id=k, label=k, values={"2026-01": known(v)})
            for k, v in [
                ("demand.agent_rate", "5"),
                ("demand.distribution_rewards", "0"),
                ("funding.sky.net", "80"),
                ("investment.maple_syrup_usdc", "999999"),
            ]
        ]
    }
    rows, _ = income_rows(
        base, date(2026, 1, 31), c, expenses("obex"), native_months={"2026-01": native}
    )
    net = next(r["metric"] for r in rows if r["id"] == "statement.net_income")
    from settle.extract.input_cache import current_scope

    assert current_scope() is None
    if reward_failure == "fatal":
        assert net["value"] is None
        assert all(
            fact[k]["value"] is None
            for k in ("opening", "closing", "capital", "income", "external_rewards")
        )
        assert "private provider configuration" not in str(fact)
    elif reward_failure:
        assert net["value"] is None and D(net["known_value"]) == 25
        assert "private provider configuration" not in str(fact)
    else:
        assert net["value"] == "75"
        assert fact["external_rewards"]["recognition"] == "receipt"


def test_strict_share_guard_rejects_missing_transfers_and_unreviewed_capital():
    p = load_prime_by_id("obex")
    v = p.venues[0]
    owner = p.alm[v.chain]
    who = "0x" + owner.value.hex().zfill(64)
    zero = "0x" + "0" * 64
    r = NS(
        block_number=11,
        log_index=1,
        topic1=zero,
        topic2=who,
        data=hex(50),
        transaction_hash="0x" + "a" * 64,
    )
    s = NS(
        prime=p, opening_pins={"ethereum": 10}, closing_pins={"ethereum": 20}, logs=lambda *a: [r]
    )
    balances = NS(balance_at=lambda c, t, h, b: 100 if b == 10 else 150)
    from dataclasses import make_dataclass

    Log = make_dataclass("Log", [(k, object) for k in vars(r)])
    actual = Log(**vars(r))
    s.logs = lambda *a: [actual]
    proof = module.strict_share_inventory(s, v, balances)
    assert proof["share_delta_raw"] == "50"
    with pytest.raises(ValueError, match="boundary balances"):
        module.strict_share_inventory(
            s, v, NS(balance_at=lambda c, t, h, b: 100 if b == 10 else 151)
        )
    actual.topic1 = "0x" + "1" * 64
    with pytest.raises(ValueError, match="reviewed capital"):
        module.strict_share_inventory(s, v, balances)


def receipt():
    block = "0x" + "a" * 64
    return dict(
        status="0x1",
        transactionHash=TX,
        blockHash=block,
        blockNumber="0x123",
        logs=[
            dict(
                address=TOKEN,
                topics=[
                    module_source_transfer(),
                    "0x" + PAYER[2:].zfill(64),
                    "0x" + RECIPIENT[2:].zfill(64),
                ],
                transactionHash=TX,
                blockHash=block,
                blockNumber="0x123",
                logIndex="0x1",
                data=hex(168084640 * 10**16),
            )
        ],
    )


def module_source_transfer():
    from settle.revenue.cash_flow.collector import TRANSFER

    return TRANSFER


def test_referral_periods_recompute_from_primary_weights_and_actual_transfer():
    d = calculate(receipt())
    assert d["by_month"]["2026-01"] == "215996.55"
    assert d["opening_2026"] == "1464849.85"
    assert sum(map(D, d["by_month"].values())) == D(d["paid"])
    changed = receipt()
    changed["logs"][0]["data"] = hex(168084540 * 10**16)
    other = calculate(changed)
    assert other["paid"] != d["paid"]
    assert other["evidence_hash"] != d["evidence_hash"]
    assert other["by_month"] != d["by_month"]
    with pytest.raises(ValueError, match="explain"):
        allocate(D("2"), weights()[0])


@pytest.mark.parametrize("bad", ["status", "receiver", "removed", "hash", "duplicate"])
def test_referral_receipt_must_be_verified(bad):
    r = deepcopy(receipt())
    if bad == "status":
        r["status"] = "0x0"
    if bad == "receiver":
        r["logs"][0]["topics"][2] = "0x" + "0" * 64
    if bad == "removed":
        r["logs"][0]["removed"] = True
    if bad == "hash":
        r["logs"][0]["blockHash"] = "0x" + "b" * 64
    if bad == "duplicate":
        r["logs"].append(deepcopy(r["logs"][0]))
    with pytest.raises(ValueError):
        calculate(r)


def test_cash_equivalent_balances_and_transfers_use_underlying_claim(monkeypatch):
    from settle.revenue.entity import cash_valuations
    from settle.revenue.entity.build import cash_rows
    from tests.unit.test_entity_reporting import OWNER, TOKEN, config, evidence, income

    c = config()
    asset = "0x" + "8" * 40
    c["tokens"]["ethereum"][TOKEN].update(cash_vault=True, underlying_decimals=0)
    c["tokens"]["ethereum"][asset] = dict(symbol="USDS", decimals=0, cash=True)
    e = evidence(c)
    e["chains"]["ethereum"]["balances"].append(
        dict(token=asset, owner=OWNER, opening="0", closing="0")
    )
    monkeypatch.setattr(cash_valuations.rpc, "eth_call", lambda *a: "0x" + asset[2:].zfill(64))
    monkeypatch.setattr(
        cash_valuations.rpc, "convert_to_assets", lambda chain, token, shares, block: shares * 2
    )
    enriched = cash_valuations.enrich(e, c)
    rows, _, _ = cash_rows(enriched, income(), c, {"records": []})
    assert next(r["metric"]["value"] for r in rows if r["id"] == "measured-cash") == "230"
    assert next(r["metric"]["value"] for r in rows if r["id"] == "opening-cash") == "200"
    assert e.get("cash_valuations") is None  # The raw capture is immutable.
    enriched["cash_valuations"]["balances"]["ethereum:" + TOKEN + ":" + OWNER + ":closing"] = (
        "99999"
    )
    with pytest.raises(ValueError, match="evidence changed"):
        cash_rows(enriched, income(), c, {"records": []})


def test_recomputed_subtotal_keeps_its_layout_metadata():
    from settle.revenue.entity.build import row, subtotal

    rows = [
        row("leaf", "Leaf", known("3")),
        row("parent", "Parent", known("1"), parent="root", depth=2, source_aggregation="subtotal"),
    ]
    subtotal(rows, "parent", "Parent", [("leaf", 1)])
    assert rows[-1]["metric"]["value"] == "3"
    assert rows[-1]["parent"] == "root" and rows[-1]["depth"] == 2


def test_receivable_and_payable_rollforwards_never_use_the_balance_residual():
    from settle.revenue.entity.build import balance_rows, row
    from settle.revenue.entity.native_ledger import skybase_balance

    c = load("skybase")
    c["historical_gar"] = {"2025-12": dict(value="10", source_refs=["primary-gar"])}
    month = "2026-01"
    facts = {
        month: dict(
            direct_dr=dict(opening_2026="50", evidence_hash="primary-referral"),
            cash_ledger=dict(received=known("20"), operating_paid=known("-5")),
            treasury=dict(closing=known("2")),
        )
    }
    income = {
        month: [
            row("statement.demand", "Demand", known("30")),
            row("expenses.operating", "Operating", known("25")),
        ]
    }

    def build(cash):
        base = balance_rows(
            None,
            {},
            date(2026, 1, 31),
            [row("measured-cash", "Cash", known(cash))],
            c,
            known("0"),
            known("10"),
            {},
            known("0"),
        )
        result = skybase_balance(base, income, facts, date(2026, 1, 31), c)
        return {r["id"]: r["metric"] for r in result}

    for cash in ("0", "999"):
        result = build(cash)
        assert D(result["assets.sky_receivable"]["value"]) == 70
        assert D(result["liabilities.other"]["value"]) == 20
        assert D(result["equity.retained"]["value"]) == 60
    assert D(build("999")["balance-gap"]["value"]) - D(build("0")["balance-gap"]["value"]) == 999

    facts[month]["cash_ledger"]["operating_paid"] = known("-35", complete=False)
    partial = build("999")
    assert D(partial["assets.prepaid_expenses"]["known_value"]) == 10
    assert D(partial["liabilities.other"]["known_value"]) == 0
    assert partial["assets.other"]["status"] == "partial"
    assert partial["liabilities.total"]["status"] == "partial"


def test_entity_refresh_uses_finalized_policy_and_rejects_swallowed_fatal_input(monkeypatch):
    from settle.extract.input_cache import InputCacheError, current_scope, mark_fatal
    from settle.revenue.entity import job

    def refresh(*args, **kwargs):
        assert current_scope() is not None
        return "revision", {"complete": True}

    monkeypatch.setattr(job, "refresh", refresh)
    assert job.finalized_refresh(as_of=date(2026, 10, 31)) == ("revision", {"complete": True})
    assert current_scope() is None

    def failed(*args, **kwargs):
        mark_fatal(InputCacheError("invalid finalized evidence"))
        return "revision", {"complete": True}

    monkeypatch.setattr(job, "refresh", failed)
    with pytest.raises(InputCacheError, match="invalid finalized evidence"):
        job.finalized_refresh(as_of=date(2026, 10, 31))
    assert current_scope() is None


def test_entity_cli_restores_persistence_policy_after_early_exit(monkeypatch):
    import os

    from settle.revenue.entity import job

    monkeypatch.delenv("SETTLE_REQUIRE_POSTGRES", raising=False)

    def interrupted():
        os.environ["SETTLE_REQUIRE_POSTGRES"] = "1"
        raise SystemExit(1)

    monkeypatch.setattr(job, "_main", interrupted)
    with pytest.raises(SystemExit):
        job.main()
    assert "SETTLE_REQUIRE_POSTGRES" not in os.environ


def test_legacy_lp_empty_fallback_cannot_turn_uncaptured_principal_into_income(monkeypatch):
    from dataclasses import replace

    c = fixture(monkeypatch)
    p = load_prime_by_id("obex")
    p = replace(p, venues=[replace(p.venues[0], lp_kind="uniswap_v3", async_allocation=None)])
    monkeypatch.setattr(module, "load_prime_by_id", lambda key: p)

    def failed(*a, **k):
        raise TimeoutError("private source details")

    monkeypatch.setattr(module, "HyperSyncV3PositionSource", lambda: NS(liquidity_events=failed))

    def legacy_fallback(*a, source, **k):
        try:
            source.liquidity_events()
        except TimeoutError:
            return pd.DataFrame(columns=["block_date", "daily_inflow"])

    monkeypatch.setattr(module.positions, "_uniswap_v3_inflow_timeseries", legacy_fallback)
    fact = module.collect(c, date(2026, 1, 31), {"chains": {}})["positions"]["V1"]
    assert fact["income"]["value"] is None
    assert "private source details" not in str(fact)


def test_native_lp_valuation_and_capital_share_the_configured_nft_manager(monkeypatch):
    from dataclasses import replace

    from settle.domain.primes import Address

    c = fixture(monkeypatch)
    p = load_prime_by_id("obex")
    manager = Address.from_str("0x" + "a" * 40)
    venue = replace(
        p.venues[0], lp_kind="uniswap_v3", nft_position_manager=manager, async_allocation=None
    )
    monkeypatch.setattr(module, "load_prime_by_id", lambda key: replace(p, venues=[venue]))
    made = []
    sources = []

    def factory(**kwargs):
        made.append(kwargs)
        return NS()

    monkeypatch.setattr(module, "HyperSyncV3PositionSource", factory)

    def value(*args, **kwargs):
        sources.append(kwargs["v3_position_source"])
        return D(100)

    monkeypatch.setattr(module.positions, "get_position_value", value)

    def flow(*args, source, **kwargs):
        assert source is sources[0]
        return pd.DataFrame(columns=["block_date", "daily_inflow"])

    monkeypatch.setattr(module.positions, "_uniswap_v3_inflow_timeseries", flow)
    module.collect(c, date(2026, 1, 31), {"chains": {}})
    assert made == [{"nfpm_per_chain": {venue.chain: manager}}]
    assert len(sources) == 2 and sources[0] is sources[1]


def test_legacy_maple_deposit_cash_opt_in_does_not_depend_on_new_async_config(monkeypatch):
    from dataclasses import replace

    from settle.revenue.entity import deposit_cash

    c = fixture(monkeypatch)
    c["actual_deposit_cash_venues"] = ["V1"]
    p = load_prime_by_id("obex")
    monkeypatch.setattr(
        module,
        "load_prime_by_id",
        lambda key: replace(p, venues=[replace(p.venues[0], async_allocation=None)]),
    )
    calls = []

    def correct(source, venue, flows, *args):
        calls.append(venue.id)
        return flows, {"actual_cash_proved": True}

    monkeypatch.setattr(deposit_cash, "correct", correct)
    module.collect(c, date(2026, 1, 31), {"chains": {}})
    assert calls == ["V1"]


def test_allocation_rewards_subtotal_only_contains_linked_reward_leaves():
    from settle.revenue.entity.build import row
    from settle.revenue.entity.native_income import refresh_families

    def leaf(key, value):
        return row(key, key, known(value), source_aggregation="leaf")

    key = "statement.family.allocation_rewards"
    rows = [
        leaf("expenses.prime_token", "500"),
        leaf("investment.venue.E20", "250"),
        leaf("demand.agent_rate", "200"),
        leaf("rewards.issuer.usdg", "10"),
        leaf("rewards.lending.e2", "5"),
        leaf("rewards.other", "99"),
        row(key, "Allocation-linked incentives and rewards", known()),
    ]
    refresh_families(rows)
    summary = next(r for r in rows if r["id"] == key)
    assert summary["metric"]["value"] == "15"
    assert [term["id"] for term in summary["components"]] == [
        "rewards.issuer.usdg",
        "rewards.lending.e2",
    ]
