"""An issuer token at the ALM is an allocation, not capital or cash revenue twice."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.domain.config import load_prime_by_id
from settle.extract.hypersync import LogRow
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue.entity.allocation_receipts import correct
from settle.revenue.entity.config import load
from settle.revenue.spark_onchain import topic


def fixture():
    config = load("grove")
    prime = load_prime_by_id("grove")
    venue = next(v for v in prime.venues if v.id == "E13")
    rule = config["allocation_receipt_sources"][venue.id][0]
    rows = [
        LogRow(
            block_number=11,
            log_index=1,
            block_time=int(datetime(2026, 5, 7, tzinfo=UTC).timestamp()),
            address=venue.token.address.hex,
            topic0=TRANSFER_TOPIC0,
            topic1=topic(rule["payer"]),
            topic2=topic(rule["owner"]),
            topic3=None,
            data="0x" + f"{3 * 10**18:064x}",
            transaction_hash="0x" + "a" * 64,
        )
    ]
    source = NS(
        prime=prime,
        logs=lambda *args: rows,
        number=lambda *args: 18,
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 5, 1), end=date(2026, 5, 31)),
    )
    flows = pd.DataFrame(
        [dict(block_date=date(2026, 5, 7), daily_inflow=D(103), cum_inflow=D(103))]
    )
    return source, venue, flows, config, rows


def test_reward_is_removed_from_capital_once_so_stock_identity_recognizes_income():
    source, venue, flows, config, rows = fixture()
    rows.append(rows[0])  # Overlapping query matches do not create more income.
    out, proof = correct(source, venue, flows, config)
    assert out.iloc[-1]["cum_inflow"] == 100
    assert D(203) - D(100) - out.iloc[-1]["cum_inflow"] == 3
    assert proof["amount"] == "3"
    assert len(proof["receipts"]) == 1
    assert flows.iloc[-1]["cum_inflow"] == 103
    assert config["tokens"]["ethereum"][venue.token.address.hex]["cash"] is False
    assert not load_prime_by_id("grove").venues[0].cash_distributions


@pytest.mark.parametrize("broken", ["payer", "owner", "date", "decimals", "cash", "internal"])
def test_unproved_rewards_cannot_reduce_capital(broken):
    source, venue, flows, config, rows = fixture()
    if broken == "payer":
        rows[0] = replace(rows[0], topic1=topic("0x" + "1" * 40))
    elif broken == "owner":
        rows[0] = replace(rows[0], topic2=topic("0x" + "1" * 40))
    elif broken == "date":
        rows[0] = replace(rows[0], block_time=int(datetime(2026, 6, 1, tzinfo=UTC).timestamp()))
    elif broken == "decimals":
        source.number = lambda *args: 6
    elif broken == "cash":
        config["tokens"]["ethereum"][venue.token.address.hex]["cash"] = True
    else:
        config["allocation_receipt_sources"][venue.id][0]["payer"] = next(
            iter(config["wallets"]["ethereum"])
        )
    with pytest.raises(ValueError):
        correct(source, venue, flows, config)


def test_absent_stream_is_not_a_guessed_reward():
    source, venue, flows, config, rows = fixture()
    config = deepcopy(config)
    config.pop("allocation_receipt_sources")
    out, proof = correct(source, venue, flows, config)
    assert out is flows and proof is None
    rows.clear()
    out, proof = correct(source, venue, flows, load("grove"))
    assert out.iloc[-1]["cum_inflow"] == 103 and proof["amount"] == "0"
