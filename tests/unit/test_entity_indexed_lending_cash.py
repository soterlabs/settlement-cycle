import pytest

from settle.domain.config import load_prime_by_id
from settle.domain.primes import Address
from settle.revenue.cash_flow.collector import TRANSFER
from settle.revenue.entity import indexed_lending_cash as lending
from settle.revenue.entity.config import load
from settle.revenue.spark_onchain import topic


@pytest.mark.parametrize("mismatch", [None, "pool", "amount", "receiver"])
def test_accepts_only_withdrawal_from_configured_owned_reserve(monkeypatch, mismatch):
    config = load("osero")
    prime = load_prime_by_id("osero")
    venue = next(v for v in prime.venues if v.id == "O1")
    owner = prime.alm[venue.chain]
    pool = Address.from_str("0x" + "1" * 40)
    tx = "0x" + "2" * 64
    raw = dict(
        address=venue.underlying.address.hex,
        topic0=TRANSFER,
        topic1=topic(venue.token.address.hex),
        topic2=topic(owner.hex),
        data="0x" + f"{10**18:064x}",
        block=20,
        tx_hash=tx,
        log_index=1,
    )
    withdraw = dict(
        address=pool.hex,
        data=raw["data"],
        logIndex="0x2",
        topics=[lending.WITHDRAW, topic(raw["address"]), topic(owner.hex), topic(owner.hex)],
    )
    if mismatch == "pool":
        withdraw["address"] = "0x" + "3" * 40
    if mismatch == "amount":
        withdraw["data"] = "0x" + f"{1:064x}"
    if mismatch == "receiver":
        withdraw["topics"][-1] = topic(pool.hex)
    monkeypatch.setattr(
        lending,
        "address_view",
        lambda _chain, _token, sig, _block: pool if sig == "POOL()" else venue.underlying.address,
    )
    monkeypatch.setattr(
        lending,
        "receipt",
        lambda *_: dict(
            blockNumber="0x14",
            logs=[
                dict(
                    address=raw["address"],
                    data=raw["data"],
                    logIndex="0x1",
                    topics=[raw["topic0"], raw["topic1"], raw["topic2"]],
                ),
                withdraw,
            ],
        ),
    )
    evidence = dict(cutoff="2026-10-31", chains={"ethereum": {"events": [raw]}})
    evidence["indexed_lending_cash"] = lending.collect(evidence, config)
    events = [dict(id=f"ethereum:{tx}:1", line_id="unclassified", amount_usd="1")]
    failures = lending.classify(events, evidence, config)
    assert bool(failures) == bool(mismatch)
    assert events[0]["line_id"] == ("unclassified" if mismatch else "allocation-changes")
    assert events[0]["amount_usd"] == "1"
