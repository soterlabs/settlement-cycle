"""Conversion principal stays out of revenue; actual fees are recognized once."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.domain.config import load_prime_by_id
from settle.extract.hypersync import LogRow
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue.entity import coin_cash
from settle.revenue.entity.config import load
from settle.revenue.spark_onchain import topic

ATOMIC = "0xd001ae433f254283fece51d4acce8c53263aa186"


def fixture():
    c = load("grove")
    p = load_prime_by_id("grove")
    v = next(v for v in p.venues if v.id == "E13")
    day = date(2026, 1, 7)
    rows = []

    def event(n, token, amount, sign, *, peer=ATOMIC, tx="0x" + "a" * 64, block=11):
        rows.append(
            LogRow(
                block_number=block,
                log_index=n,
                block_time=int(datetime(2026, 1, 7, tzinfo=UTC).timestamp()),
                address=token,
                topic0=TRANSFER_TOPIC0,
                topic1=topic(peer if sign > 0 else coin_cash.HOLDER),
                topic2=topic(coin_cash.HOLDER if sign > 0 else peer),
                topic3=None,
                data="0x" + f"{amount * 10 ** c['tokens']['ethereum'][token]['decimals']:064x}",
                transaction_hash=tx,
            )
        )

    source = NS(
        prime=p,
        logs=lambda *args: rows,
        number=lambda chain, token, *args: c["tokens"][chain][token]["decimals"],
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 1, 1), end=date(2026, 1, 31)),
    )
    return c, v, source, rows, day, event


@pytest.mark.parametrize("buy", [True, False])
def test_atomic_conversion_uses_cash_capital_and_keeps_fee_out_of_principal(buy):
    c, v, source, rows, day, event = fixture()
    event(1, coin_cash.RLUSD, 100, 1 if buy else -1)
    event(2, coin_cash.USDC, 101 if buy else 99, -1 if buy else 1)
    flow = pd.DataFrame([dict(block_date=day, daily_inflow=D(100 if buy else -100))])
    out, proof = coin_cash.correct(source, v, flow, c)
    assert out.iloc[-1]["cum_inflow"] == (101 if buy else -99)
    assert proof["operations"][0]["revenue"] == "-1"
    native = dict(
        positions={v.id: dict(evidence=dict(reconstruction=dict(coin_cash_conversions=proof)))}
    )
    cash = coin_cash.classifications(native)
    assert next(iter(cash.values()))["amount"] == (-101 if buy else 99)
    rows.pop()
    with pytest.raises(ValueError, match="opposite gross"):
        coin_cash.correct(source, v, flow, c)


def test_existing_reviewed_cross_transaction_group_needs_all_actual_receipts(monkeypatch):
    c, v, source, rows, day, event = fixture()
    txs = ["0x" + h * 64 for h in ("a", "b", "c")]
    monkeypatch.setattr(
        coin_cash,
        "GROUPS",
        ((((txs[0], 11, D(100)),), ((txs[1], 12, D(60)), (txs[2], 13, D(39))), False),),
    )
    event(1, coin_cash.RLUSD, 100, -1, peer=coin_cash.WALLET, tx=txs[0])
    event(2, coin_cash.USDC, 60, 1, peer=coin_cash.WALLET, tx=txs[1], block=12)
    flow = pd.DataFrame([dict(block_date=day, daily_inflow=D(-100))])
    with pytest.raises(ValueError, match="incomplete"):
        coin_cash.correct(source, v, flow, c)
    event(3, coin_cash.USDC, 39, 1, peer=coin_cash.WALLET, tx=txs[2], block=13)
    out, proof = coin_cash.correct(source, v, flow, c)
    assert out.iloc[-1]["cum_inflow"] == -99
    assert proof["operations"][0]["revenue"] == "-1"
    rows[-1] = replace(rows[-1], data="0x" + f"{40 * 10**6:064x}")
    with pytest.raises(ValueError, match="differs"):
        coin_cash.correct(source, v, flow, c)


def test_unknown_issuer_settlement_cannot_be_assumed_capital_or_closed_by_amount():
    c, v, source, _rows, day, event = fixture()
    event(1, coin_cash.RLUSD, 100, -1, peer=coin_cash.WALLET, tx="0x" + "f" * 64)
    flow = pd.DataFrame([dict(block_date=day, daily_inflow=D(-100))])
    with pytest.raises(ValueError, match="explicit event link"):
        coin_cash.correct(source, v, flow, c)
