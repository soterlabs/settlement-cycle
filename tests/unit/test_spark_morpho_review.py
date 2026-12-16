from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from settle.revenue.spark_morpho_review import (
    base_changes,
    base_income,
    blue_chip,
    proof,
    vault_income,
)
from settle.revenue.spark_onchain import CURATORS, ETH_ALM, topic


def test_vault_cash_and_curation():
    records = proof()["vaults"]
    assert sum(r["count"] for month in records.values() for r in month.values()) == 31877
    may = records["2026-05"]["S11"]
    rebate = D("21279.4272298959464")
    assert vault_income(may, 0, rebate) + rebate == D("212792.756912")
    octob = records["2026-10"]["S65"]
    assert vault_income(octob, "184.66", "17248") + 17248 == D("172468.497916")
    with pytest.raises(ValueError, match="pins"):
        blue_chip(
            dict(cutoff="2026-10-31", opening_pins={"ethereum": 1}, closing_pins={"ethereum": 2})
        )


def test_ops_transfer_and_mark():
    claim, gain, closing = base_changes("2026-11")
    assert round(claim, 2) == D("72096.47")
    assert round(gain, 2) == D("-19587.30")
    assert round(closing, 2) == D("51842.47")
    old_flow = D("666.7005568478557025991593781291534912")
    assert round(claim + gain - old_flow, 8) == round(closing, 8)
    claim, change, later = base_changes("2026-12")
    assert not claim and change == later - closing
    assert (
        base_income({"rewards": {"morpho_base": {"status": "available", "receipts": []}}}) is None
    )


def test_next_period_nonzero_principal_and_in_kind_guard():
    token = next(v[2] for v in CURATORS if v[0] == "S65")
    event = SimpleNamespace(
        block_number=9,
        transaction_hash="0xdead",
        log_index=2,
        topic1=topic(ETH_ALM),
        topic2=topic(token),
        address="0xdac17f958d2ee523a2206206994597c13d831ec7",
        data=hex(9900000),
    )
    doc = dict(cutoff="2026-12-31", opening_pins={"ethereum": 1}, closing_pins={"ethereum": 10})
    source = SimpleNamespace(
        number=lambda _c, _t, _s, block, _a: 10000000 if block == 10 else 0, logs=lambda *_: [event]
    )
    record = blue_chip(doc, source)["S65"]
    assert vault_income(record, 0, 0) == D("0.1")
    event.address = token
    with pytest.raises(ValueError, match="in-kind"):
        blue_chip(doc, source)
