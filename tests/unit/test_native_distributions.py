"""Receipt-only facilities must never mistake an offchain notional for revenue."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.domain.config import load_prime_by_id
from settle.revenue.entity.config import load
from settle.revenue.entity.distributions import collect, principal


def test_warehouse_receipts_exclude_prior_period_and_use_configured_payer_and_holder():
    p = load_prime_by_id("grove")
    v = next(v for v in p.venues if v.id == "E42")
    calls = []

    def inflows(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame(
            [
                dict(block_date=date(2026, 8, 31), cum_inflow=D(100)),
                dict(block_date=date(2026, 9, 15), cum_inflow=D(350)),
            ]
        )

    period = NS(start=date(2026, 9, 1), end=date(2026, 9, 30))
    c = load("grove")
    result = collect(
        p, v, period, {"ethereum": {"closing": 123}}, NS(directed_inflow_timeseries=inflows), c
    )
    assert result["value"] == "250" and result["recognition"] == "receipt"
    assert calls[0]["from_addr"] == v.cash_distributions[0].payer.value
    assert calls[0]["to_addr"] == p.alm[v.chain].value
    assert result["evidence"][0]["block"] == 123
    assert principal(v, date(2026, 7, 1)) == 0
    assert principal(v, date(2026, 9, 30)) == D(375250001)
    assert D(result["value"]) != principal(v, period.end)
    with pytest.raises(ValueError, match="holder/boundary"):
        collect(p, v, period, {}, NS(directed_inflow_timeseries=inflows), c)


def test_distribution_failure_and_unpriced_token_are_not_zero():
    p = load_prime_by_id("grove")
    v = next(v for v in p.venues if v.id == "E42")
    period = NS(start=date(2026, 9, 1), end=date(2026, 9, 30))
    c = load("grove")

    def failure(**kwargs):
        raise TimeoutError("provider unavailable")

    with pytest.raises(TimeoutError):
        collect(
            p, v, period, {"ethereum": {"closing": 123}}, NS(directed_inflow_timeseries=failure), c
        )
    c["tokens"]["ethereum"][v.cash_distributions[0].token.hex]["symbol"] = "WETH"
    with pytest.raises(ValueError, match="unpriced"):
        collect(
            p, v, period, {"ethereum": {"closing": 123}}, NS(directed_inflow_timeseries=failure), c
        )


def test_warehouse_funding_schedule_excludes_expenses_and_deduplicates_msc():
    p = load_prime_by_id("grove")
    v = next(v for v in p.venues if v.id == "E42")
    facility = load("grove")["distribution_facility_cash"]["E42"]
    steps = (
        (date(2026, 10, 31), D(375250001)),
        (date(2026, 11, 11), D(375250001)),
        (date(2026, 11, 12), D(408500001)),
        (date(2026, 11, 30), D(408500001)),
    )
    schedule = [s for s in v.notional_principal_usd if s.start_date < steps[2][0]]
    for day, expected in steps:
        assert principal(replace(v, notional_principal_usd=schedule), day, facility) == expected

    msc_step = replace(schedule[-1], start_date=steps[2][0], amount=steps[2][1])
    updated = replace(v, notional_principal_usd=[*schedule, msc_step])
    assert principal(updated, steps[-1][0], facility) == steps[-1][1]


def test_warehouse_cash_classifies_reviewed_logs_only():
    from settle.revenue.entity.build import cash_rows
    from tests.unit.test_entity_reporting import OWNER, config, event, evidence, find, income

    c = config()
    facility = c["distribution_facility_cash"]["E42"]
    c["wallets"]["ethereum"] = {facility["sender"]: c["wallets"]["ethereum"][OWNER]}
    c["tokens"]["ethereum"] = {facility["token"]: dict(symbol="USDC", decimals=6, cash=True)}
    transfers = []
    for identity, movement in facility["movements"].items():
        if not movement["date"].startswith("2026-11"):
            continue
        _, tx_hash, index = identity.split(":")
        transfer = event(
            int(index), facility["sender"], facility["relay"], int(movement["amount"]) * 10**6
        )
        transfer.update(
            tx_hash=tx_hash,
            address=facility["token"],
            timestamp=int(datetime.fromisoformat(movement["date"]).replace(tzinfo=UTC).timestamp()),
        )
        transfers.append(transfer)
    proof = {**evidence(c, transfers), "cutoff": "2026-11-30"}
    proof["chains"]["ethereum"]["balances"] = [
        dict(token=facility["token"], owner=facility["sender"], opening="0", closing="0")
    ]
    rows, events, _ = cash_rows(proof, income(), c, {"records": []})
    assert D(find(rows, "allocation-changes")["value"]) == D(-33250000)
    # D-278: the Nov 28 transfers are a refundable deposit, not an expense.
    assert D(find(rows, "investments")["value"]) == D(-5250000)
    assert D(find(rows, "expenses-paid")["value"] or 0) == 0
    assert all(e["classification_source"] == facility["source"] for e in events)

    unknown = {**transfers[0], "log_index": 1}
    proof["chains"]["ethereum"]["events"] = [unknown]
    _, events, _ = cash_rows(proof, income(), c, {"records": []})
    assert events[0]["line_id"] == "unclassified"
    with pytest.raises(ValueError, match="differs from the captured transfer"):
        changed = {**transfers[0], "data": transfers[1]["data"]}
        proof["chains"]["ethereum"]["events"] = [changed]
        cash_rows(proof, income(), c, {"records": []})


def test_currency_receipts_replace_the_archive_row_without_double_counting():
    from settle.revenue.entity.build import row
    from settle.revenue.entity.native_income import apply
    from settle.revenue.entity.project import known
    from tests.unit.test_entity_reporting import find

    c = dict(
        prime="test",
        revision="test",
        venues=[dict(id="X", label="USDG", pricing_category="A")],
        cash_venue_ids=[],
        noncash_venues=[],
        income_venues=[dict(venue="X", key="usdg", row_id="rewards.issuer.usdg")],
    )
    fact = dict(
        prime="test",
        cutoff="2026-09-30",
        configuration_revision="test",
        positions={"X": dict(income=known("250", recognition="receipt"))},
    )
    rows = [
        row(k, k, known(v), source_aggregation="leaf")
        for k, v in [
            ("rewards.issuer.usdg", "99"),
            ("statement.noninterest_income", "0"),
            ("statement.noninterest_expense", "0"),
            ("statement.funding", "0"),
        ]
    ]
    result = apply(rows, fact, date(2026, 9, 30), c)
    assert sum(r["id"] == "rewards.issuer.usdg" for r in result) == 1
    assert find(result, "rewards.issuer.usdg")["value"] == "250"
    assert find(result, "statement.interest")["value"] == "250"
