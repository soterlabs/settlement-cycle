"""A reviewed inter-prime sale uses paid consideration, not an estimated share NAV."""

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
from settle.revenue.entity.config import load
from settle.revenue.entity.share_sale_cash import classifications, correct
from settle.revenue.spark_onchain import topic


def fixture():
    config = load("grove")
    prime = load_prime_by_id("grove")
    venue = next(v for v in prime.venues if v.id == "E37")
    rule = config["matched_share_sales"]["E37"][0]
    common = dict(
        block_time=int(datetime(2026, 7, 20, tzinfo=UTC).timestamp()),
        topic0=TRANSFER_TOPIC0,
        topic3=None,
    )
    rows = [
        LogRow(
            **common,
            block_number=20,
            log_index=1,
            address=venue.token.address.hex,
            topic1=topic(rule["owner"]),
            topic2=topic(rule["counterparty"]),
            data="0x" + f"{100 * 10**6:064x}",
            transaction_hash=rule["share_tx"],
        ),
        LogRow(
            **common,
            block_number=18,
            log_index=2,
            address=rule["cash_token"],
            topic1=topic(rule["counterparty"]),
            topic2=topic(rule["owner"]),
            data="0x" + f"{108 * 10**18:064x}",
            transaction_hash=rule["cash_tx"],
        ),
    ]
    source = NS(
        prime=prime,
        logs=lambda *args: rows,
        number=lambda *args: 18,
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 30},
        period=NS(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    flow = pd.DataFrame([dict(block_date=date(2026, 7, 20), daily_inflow=D(-110))])
    return source, venue, flow, config, rows


def run(source, venue, flow, config):
    return correct(
        source, venue, flow, NS(block_at_or_before=lambda *args: 29), lambda block: D("1.1"), config
    )


def test_actual_consideration_determines_capital_and_cash_flow_classification_once():
    source, venue, flow, config, rows = fixture()
    out, proof = run(source, venue, flow, config)
    assert out.iloc[-1]["cum_inflow"] == -108
    assert D(0) - D(100) - out.iloc[-1]["cum_inflow"] == 8
    assert flow.iloc[-1]["daily_inflow"] == -110
    native = dict(
        positions={venue.id: dict(evidence=dict(reconstruction=dict(share_sale_cash=proof)))}
    )
    mapped = classifications(native)
    assert list(mapped.values()) == [dict(token=rows[1].address, amount=D(108))]
    assert next(iter(mapped)) == f"ethereum:{rows[1].transaction_hash}:2"
    proof["links"][0]["actual_cash"] = "109"
    with pytest.raises(ValueError, match="hash"):
        classifications(native)


@pytest.mark.parametrize(
    "broken", ["cash_missing", "shares_missing", "date", "owner", "decimals", "reused"]
)
def test_sale_requires_both_exact_owned_legs(broken):
    source, venue, flow, config, rows = fixture()
    if broken == "cash_missing":
        rows.pop()
    elif broken == "shares_missing":
        rows.pop(0)
    elif broken == "date":
        rows[1] = replace(rows[1], block_time=int(datetime(2026, 7, 19, tzinfo=UTC).timestamp()))
    elif broken == "owner":
        rows[1] = replace(rows[1], topic2=topic("0x" + "a" * 40))
    elif broken == "decimals":
        source.number = lambda *args: 6
    else:
        config["matched_share_sales"][venue.id].append(
            deepcopy(config["matched_share_sales"][venue.id][0])
        )
    with pytest.raises(ValueError):
        run(source, venue, flow, config)


def test_no_other_period_is_adjusted_or_queried():
    source, venue, flow, config, _rows = fixture()
    source.period = NS(start=date(2026, 6, 1), end=date(2026, 6, 30))
    source.logs = lambda *args: pytest.fail("Out-of-period sale must not query or change capital")
    out, proof = run(source, venue, flow, config)
    assert out is flow and proof is None
