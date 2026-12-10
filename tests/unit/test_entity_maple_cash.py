from copy import deepcopy
from datetime import date

import pytest

from settle.domain.config import load_prime_by_id
from settle.revenue.entity import maple_cash
from settle.revenue.entity.config import load
from settle.revenue.spark_onchain import topic


@pytest.mark.parametrize("mismatch", [None, "gross_amount", "missing_log", "already_classified"])
def test_queue_receipt_requires_complete_owned_payment_proof(monkeypatch, mismatch):
    config = load("obex")
    prime = load_prime_by_id("obex")
    venue = next(v for v in prime.venues if v.id == "V1")
    sender = venue.token.address.hex
    owner = prime.alm[venue.chain].hex
    asset = venue.underlying.address.hex
    tx = "0x" + "a" * 64
    event_id = f"ethereum:{tx}:12"
    raw = dict(
        address=asset,
        topic1=topic(sender),
        topic2=topic(owner),
        tx_hash=tx,
        log_index=12,
        data=hex(200_017_210_510287),
    )
    payment = dict(
        block=20,
        block_date=date(2026, 11, 19),
        transaction_hash=tx,
        token=sender,
        owner=owner,
        cash_paid_raw=str(int(raw["data"], 16)),
        source_identities=[f"{tx}:12"],
        request_payment_identities=[f"{tx}:13"],
    )
    if mismatch == "gross_amount":
        payment["cash_paid_raw"] = "1"
    if mismatch == "missing_log":
        payment["source_identities"] = []
    evidence = dict(
        cutoff="2026-11-30",
        chains={
            "ethereum": dict(
                events=[raw], pins=dict(opening=dict(block=10), closing=dict(block=25))
            )
        },
    )

    def payments(_prime, _venue, period, *, opening_block, **_kwargs):
        assert period.start == date(2026, 11, 1)
        assert opening_block == 10 and period.pin_blocks[venue.chain] == 25
        return [payment]

    monkeypatch.setattr(maple_cash, "capital_events", payments)
    evidence["maple_queue"] = maple_cash.collect(evidence, config)
    events = [
        dict(
            id=event_id,
            source_event_id=event_id,
            block=20,
            tx_hash=tx,
            chain="ethereum",
            token=asset,
            line_id="unclassified",
            amount_usd="200017210.510287",
            **{"from": sender, "to": owner},
        )
    ]
    if mismatch == "already_classified":
        events[0]["line_id"] = "external-receipts"
    before = deepcopy(events)
    assert maple_cash.classify(events, evidence, config) == {}
    if mismatch:
        assert events == before
    else:
        assert events[0]["line_id"] == "allocation-changes"
        assert events[0]["amount_usd"] == before[0]["amount_usd"]
        assert events[0]["classification_evidence"]["queue_events"] == [f"{tx}:13"]
    evidence["maple_queue"]["payments"][0]["cash_paid_raw"] = "8"
    with pytest.raises(ValueError, match="evidence differs"):
        maple_cash.classify(events, evidence, config)


def test_request_without_cash_does_not_trigger_queue_collection(monkeypatch):
    config = load("obex")
    monkeypatch.setattr(
        maple_cash, "capital_events", lambda *a, **k: pytest.fail("No paid cash to verify")
    )
    evidence = dict(cutoff="2026-11-30", chains={"ethereum": {"events": []}})
    assert maple_cash.collect(evidence, config)["payments"] == []
