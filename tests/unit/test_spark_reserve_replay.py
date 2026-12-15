from decimal import Decimal

import pytest

from settle.revenue.spark_reserve_replay import (
    RESERVE,
    USDS,
    _replay,
    monthly,
    translate_interest,
)


def test_interest_only_and_unchanged_daily_source():
    row = dict(status="available", value="8", interest_units=".004")
    assert translate_interest(row, None) is row
    for supply in [True, False]:
        source = {**row, "reconciliation": row} if supply else row
        actual = translate_interest(source, {"eth_usd": "2500"}, supply=supply)
        assert Decimal(actual["value"]) == 10
        assert actual["daily_translation_value"] == row["value"] == "8"
    assert monthly({"cutoff": "2026-09-29"}) is None
    assert monthly({"cutoff": "2026-11-30"}) is None


def test_reserve_carry_actual_sale_and_reward_basis():
    receipt = dict(
        identity="log",
        coin="reward",
        token="token",
        tx="in",
        block=4,
        dst="wallet",
        units="2",
        timestamp=66,
    )
    empty = dict(status="available", receipts=[], value="0")
    treasury = dict(
        fees={RESERVE: empty},
        rewards={"morpho": dict(empty, receipts=[receipt], value="7"), "avax": empty},
        gains={
            RESERVE: dict(inventory_bridge=dict(opening_value="10", closing_value="3")),
            "morpho": {"value": "1"},
            "avax": {"value": "0"},
        },
    )
    sale = dict(
        block=5,
        tx="out",
        asset="weth",
        token=USDS,
        cash_raw=str(9 * 10**18),
        units_raw="10",
        log=3,
        out_log=1,
    )
    inputs = dict(
        sales=[sale], marks={"log": dict(receipt, pair="MORPHOUSDT", open_ms=60000, price="5")}
    )
    first = dict(block=2, ops=dict(assets={"WBTC": [10**8, 2 * 10**8]}))
    last = dict(block=6, ops=dict(assets={}), wallets=dict(eth=1, updated=50), open_ms=60000)
    result = _replay(treasury, inputs, first, last)
    assert Decimal(result["gains"][RESERVE]) == 0
    assert Decimal(result["rewards"]["morpho"]) == 10
    assert Decimal(result["gains"]["morpho"]) == -2
    with pytest.raises(ValueError, match="Invalid Ops sale"):
        _replay(treasury, dict(inputs, sales=[sale, sale]), first, last)
    with pytest.raises(ValueError, match="Unreviewed"):
        _replay(treasury, dict(inputs, marks={}), first, last)
    receipt["units"] = "3"
    with pytest.raises(ValueError, match="units"):
        _replay(treasury, inputs, first, last)
