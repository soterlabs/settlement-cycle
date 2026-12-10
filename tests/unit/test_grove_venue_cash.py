import pytest

from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue.entity import grove_venue_cash as cash
from settle.revenue.entity.transaction_scan import POLICY
from settle.revenue.spark_onchain import topic
from settle.revenue.verification import digest


@pytest.mark.parametrize("with_ausd", [True, False])
def test_pool_swap_requires_the_owned_non_cash_leg(with_ausd):
    owner = cash.agora.HOLDER
    pool = "0x" + "1" * 40
    logs = (
        [
            dict(
                address=cash.AUSD,
                topics=[TRANSFER_TOPIC0, topic(owner), topic(pool)],
                data=hex(40_000_000),
            )
        ]
        if with_ausd
        else []
    )
    swap = dict(
        address=pool,
        topics=[cash.SWAP, topic(owner), topic(owner)],
        data="0x" + "".join(f"{word:064x}" for word in (40_000_000, 2**256 - 39_999_000, 1, 1, 1)),
    )
    assert cash.pool_event(swap, pool, owner, "", 39_999_000, logs) == with_ausd


@pytest.mark.parametrize("ambiguous", [True, False])
def test_agora_matches_exact_nonoverlapping_redemption_groups(ambiguous):
    owner = cash.agora.HOLDER

    def transfer(index, token, sender, receiver, amount):
        return dict(
            id=f"event:{index}",
            chain="ethereum",
            block=1,
            log_index=index,
            timestamp=10 + index,
            address=token,
            sender=sender,
            receiver=receiver,
            topic0=TRANSFER_TOPIC0,
            topic3=None,
            data=f"0x{amount * 10**6:064x}",
        )

    events = [
        transfer(1, cash.AUSD, owner, cash.agora.REDEEM_WALLET, 10),
        transfer(2, cash.AUSD, owner, cash.agora.REDEEM_WALLET, 90),
        transfer(3, cash.USDC, cash.agora.WALLET, owner, 100),
    ]
    if ambiguous:
        events.append(transfer(4, cash.USDC, cash.agora.WALLET, owner, 100))
    report = dict(
        schema_version=POLICY,
        chains={"ethereum": {"status": "available"}},
        summary={"financial_postings": 0},
        events=events,
        candidates=[],
    )
    proof = cash.match_agora(dict(report, evidence_hash=digest(report)))
    if ambiguous:
        assert proof == {}
    else:
        assert proof == {"event:3": {"amount": "100", "position_events": ["event:1", "event:2"]}}
