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


def test_missing_capital_keeps_closing_stock_but_never_manufactures_revenue(monkeypatch):
    c = fixture(monkeypatch, broken=True)
    fact = module.collect(c, date(2026, 1, 31), {"chains": {}})["positions"]["V1"]
    assert fact["income"]["status"] == "unavailable"
    assert fact["capital"]["value"] is None
    assert D(fact["closing"]["value"]) == 1500100
    assert fact["income"]["reason"].endswith("TimeoutError")
    assert "provider configuration" not in str(fact)


def test_native_revenue_feeds_signed_statement_totals_not_closing_value(monkeypatch):
    c = fixture(monkeypatch)
    c.pop("monthly_income")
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
