"""Actual deposits replace capital estimates; unproved funds never become yield."""

from dataclasses import make_dataclass
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.domain.config import load_prime_by_id
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.normalize.sources.hypersync_venue_events import DEPOSIT
from settle.revenue.entity.deposit_cash import correct
from settle.revenue.spark_onchain import topic


def fixture():
    prime = load_prime_by_id("obex")
    venue = prime.venues[0]
    day = date(2026, 1, 7)
    who = topic(prime.alm[venue.chain].hex)
    fields = dict(
        address=venue.token.address.hex,
        topic0=DEPOSIT,
        topic1=who,
        topic2=who,
        data="0x" + f"{108 * 10**6:064x}{100 * 10**6:064x}",
        transaction_hash="0x" + "a" * 64,
        block_number=11,
        log_index=1,
        block_time=int(datetime(2026, 1, 7, tzinfo=UTC).timestamp()),
    )
    Log = make_dataclass("Log", [(key, object) for key in fields])
    logs = [
        Log(**fields),
        Log(
            **{
                **fields,
                "topic0": TRANSFER_TOPIC0,
                "topic1": "0x" + "0" * 64,
                "data": "0x" + f"{100 * 10**6:064x}",
                "log_index": 2,
            }
        ),
        Log(
            **{
                **fields,
                "address": venue.underlying.address.hex,
                "topic0": TRANSFER_TOPIC0,
                "topic2": topic(venue.token.address.hex),
                "data": "0x" + f"{108 * 10**6:064x}",
                "log_index": 3,
            }
        ),
    ]
    source = NS(
        prime=prime,
        logs=lambda *a: logs,
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 1, 1), end=date(2026, 1, 31)),
    )
    flows = pd.DataFrame(
        [
            dict(block_date=day, daily_inflow=D(110)),
            dict(block_date=date(2026, 1, 9), daily_inflow=D(-20)),
        ]
    )
    return source, venue, flows, logs


def test_actual_deposit_cash_replaces_nav_and_preserves_queued_withdrawal_base():
    source, venue, flows, _ = fixture()
    result, proof = correct(
        source, venue, flows, NS(block_at_or_before=lambda *a: 15), lambda b: D("1.1")
    )
    assert result.iloc[0]["daily_inflow"] == 108
    assert result.iloc[1]["daily_inflow"] == -20
    assert result.iloc[-1]["cum_inflow"] == 88
    assert D(proof["corrections"][0]["replaced_share_nav"]) == 110
    assert len(proof["events_hash"]) == 64


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_unexplained_mint_or_underlying_cash_fails_closed(missing):
    source, venue, flows, logs = fixture()
    logs.pop(missing)
    with pytest.raises(ValueError, match="must match"):
        correct(source, venue, flows, NS(block_at_or_before=lambda *a: 15), lambda b: D("1.1"))
