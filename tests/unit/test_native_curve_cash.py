"""Intramonth Curve positions earn yield without treating capital as revenue."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from settle.domain.config import load_prime_by_id
from settle.domain.primes import Address
from settle.extract.hypersync import LogRow
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue.entity.config import load
from settle.revenue.entity.curve_cash import (
    ADD,
    REMOVE,
    classifications,
    collect,
    liquidity_amounts,
)
from settle.revenue.spark_onchain import topic


def fixture():
    p, config = load_prime_by_id("grove"), load("grove")
    v = next(v for v in p.venues if v.id == "E11")
    owner, pool = p.alm[v.chain].hex, v.token.address.hex
    usdc = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
    ausd = "0x00000000efe302beaa2b3e6e1b18d08d69a9012a"
    zero = "0x" + "0" * 40

    def event(n, token, amount, sender, recipient, tx):
        return LogRow(
            block_number=11 if tx == "a" else 12,
            log_index=n,
            block_time=int(datetime(2026, 2, 15, tzinfo=UTC).timestamp()),
            address=token,
            topic0=TRANSFER_TOPIC0,
            topic1=topic(sender),
            topic2=topic(recipient),
            topic3=None,
            data="0x" + f"{amount:064x}",
            transaction_hash="0x" + tx * 64,
        )

    shares = [
        event(1, pool, 100 * 10**18, zero, owner, "a"),
        event(2, pool, 100 * 10**18, owner, zero, "b"),
    ]
    cash = [
        event(3, usdc, 100 * 10**6, owner, pool, "a"),
        event(4, usdc, 109 * 10**6, pool, owner, "b"),
    ]
    markers = [
        replace(
            r,
            address=pool,
            log_index=20 + n,
            topic0=kind,
            topic1=topic(owner),
            topic2=None,
            data="0x" + "".join(f"{w:064x}" for w in words),
        )
        for n, (r, kind, words) in enumerate(
            [
                (cash[0], ADD, [128, 224, 100, 100, 2, 100 * 10**6, 0, 2, 0, 0]),
                (cash[1], REMOVE, [96, 192, 0, 2, 109 * 10**6, 0, 0]),
            ]
        )
    ]
    source = NS(
        prime=p,
        logs=lambda chain, selections: (
            markers
            if selections[0]["topics"][0] == [ADD, REMOVE]
            else shares
            if selections[0]["address"] == [pool]
            else cash
        ),
        markers=markers,
        code=lambda *args: "0x1234",
        number=lambda chain, token, *args: 18 if token == pool else 6,
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 2, 1), end=date(2026, 2, 28)),
    )
    position = NS(balance_at=lambda *args: 0)
    state = NS(read_pool=lambda *args: NS(coins=[Address.from_str(usdc), Address.from_str(ausd)]))
    return source, v, position, state, config, shares, cash, event


def test_opened_and_closed_position_recognizes_actual_yield_and_classifies_cash():
    source, v, position, state, config, _, cash, _ = fixture()
    flow, proof = collect(source, v, position, state, config)
    assert flow.iloc[-1]["cum_inflow"] == -9
    assert D(0) - D(0) - flow.iloc[-1]["cum_inflow"] == 9
    native = dict(
        positions={v.id: dict(evidence=dict(reconstruction=dict(curve_liquidity_cash=proof)))}
    )
    mapped = classifications(native)
    assert [r["amount"] for r in mapped.values()] == [-100, 109]
    assert all(r["token"] == cash[0].address for r in mapped.values())
    proof["closing_shares_raw"] = "1"
    with pytest.raises(ValueError, match="hash"):
        classifications(native)


@pytest.mark.parametrize(
    "broken",
    [
        "cash_missing",
        "inventory",
        "direct_transfer",
        "mixed_cash",
        "mixed_lp",
        "unpin",
        "decimals",
        "marker_missing",
        "cash_differs",
        "duplicate_liquidity",
    ],
)
def test_ambiguous_or_incomplete_capital_fails_closed(broken):
    source, v, position, state, config, shares, cash, _event = fixture()
    if broken == "cash_missing":
        cash.pop()
    elif broken == "inventory":
        position.balance_at = lambda *args: 1 if args[-1] == 20 else 0
    elif broken == "direct_transfer":
        shares[0] = replace(shares[0], topic1=topic("0x" + "a" * 40))
    elif broken == "mixed_cash":
        cash.append(replace(cash[0], log_index=5, topic1=cash[0].topic2, topic2=cash[0].topic1))
    elif broken == "mixed_lp":
        shares[1] = replace(shares[1], transaction_hash=shares[0].transaction_hash, block_number=11)
    elif broken == "unpin":
        cash[0] = replace(cash[0], block_number=9)
    elif broken == "marker_missing":
        source.markers.pop()
    elif broken == "cash_differs":
        cash[0] = replace(cash[0], data="0x" + f"{99 * 10**6:064x}")
    elif broken == "duplicate_liquidity":
        source.markers.append(replace(source.markers[0], log_index=99))
    else:
        source.number = lambda *args: 8
    with pytest.raises(ValueError):
        collect(source, v, position, state, config)


def test_swaps_without_lp_changes_do_not_change_position_capital():
    source, v, position, state, config, _, cash, _ = fixture()
    cash.append(replace(cash[0], log_index=8, transaction_hash="0x" + "c" * 64))
    flow, proof = collect(source, v, position, state, config)
    assert flow.iloc[-1]["cum_inflow"] == -9
    assert len(proof["cash"]) == 2


def test_non_cash_underlying_is_not_classified_as_cash():
    source, v, position, state, config, _, cash, _ = fixture()
    cash[:] = [replace(r, address="0x00000000efe302beaa2b3e6e1b18d08d69a9012a") for r in cash]
    for i, marker in enumerate(source.markers):
        words = [int(marker.data[n : n + 64], 16) for n in range(2, len(marker.data), 64)]
        head = 4 if marker.topic0 == ADD else 3
        words[head + 1], words[head + 2] = words[head + 2], words[head + 1]
        source.markers[i] = replace(marker, data="0x" + "".join(f"{w:064x}" for w in words))
    _, proof = collect(source, v, position, state, config)
    native = dict(
        positions={v.id: dict(evidence=dict(reconstruction=dict(curve_liquidity_cash=proof)))}
    )
    assert classifications(native) == {}


def test_undeployed_empty_pool_is_zero_only_without_owned_history():
    source, v, position, state, config, shares, cash, _ = fixture()
    source.code = lambda *args: "0x"
    shares.clear()
    cash.clear()
    flow, proof = collect(source, v, position, state, config)
    assert flow.empty
    assert proof["method"] == "not_deployed_no_owned_history"
    position.balance_at = lambda *args: 1
    with pytest.raises(ValueError):
        collect(source, v, position, state, config)


@pytest.mark.parametrize(
    "words",
    [
        [0, 224, 0, 0, 2, 100, 0, 2, 0, 0],
        [128, 224, 0, 0, 3, 100, 0, 2, 0, 0],
        [128, 224, 0, 0, 2, 100, 0, 2],
        [128, 224, 0, 0, 2, 100, 0, 2, 0, 0, 999],
    ],
)
def test_liquidity_dynamic_arrays_are_strict(words):
    with pytest.raises(ValueError):
        liquidity_amounts(NS(topic0=ADD, data="0x" + "".join(f"{w:064x}" for w in words)))
