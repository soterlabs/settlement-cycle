"""A custody migration is not principal, an airdrop, or a tolerance adjustment."""

from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace as NS

import pytest

from settle.domain.config import load_prime_by_id
from settle.extract.hypersync import LogRow
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.normalize.allocation_async_vaults import REDEEM_REQUEST
from settle.revenue.entity.centrifuge_cash import collect
from settle.revenue.entity.centrifuge_migrations import ISSUE
from settle.revenue.entity.config import load
from settle.revenue.spark_onchain import topic


def fixture():
    p, config = load_prime_by_id("grove"), load("grove")
    v = next(v for v in p.venues if v.id == "E8")
    rule = config["centrifuge_custody_migrations"][v.id][0]
    owner = p.alm[v.chain].hex
    manager, spoke = int("a" * 40, 16), int("b" * 40, 16)
    zero = topic("0x" + "0" * 40)

    def data(words):
        return "0x" + "".join(f"{w:064x}" for w in words)

    def event(block, n, address, kind, tx, words, sender, receiver, third=None):
        return LogRow(
            block_number=block,
            log_index=n,
            block_time=int(datetime(2026, 11, 7, tzinfo=UTC).timestamp()),
            address=address,
            topic0=kind,
            transaction_hash=tx,
            data=data(words),
            topic1=sender,
            topic2=receiver,
            topic3=third,
        )

    request = rule["request_transaction"]
    first, last = rule["issue_transactions"]
    rows = [
        event(
            11,
            1,
            v.token.address.hex,
            TRANSFER_TOPIC0,
            request,
            [100],
            topic(owner),
            topic(f"0x{manager:040x}"),
        ),
        event(
            11,
            2,
            v.centrifuge_vault.hex,
            REDEEM_REQUEST,
            request,
            [int(owner, 16), 100],
            topic(owner),
            topic(owner),
            zero,
        ),
        event(13, 3, v.token.address.hex, TRANSFER_TOPIC0, first, [1], zero, topic(owner)),
        event(14, 4, v.token.address.hex, TRANSFER_TOPIC0, last, [99], zero, topic(owner)),
    ]
    issues = [
        event(
            block,
            20 + i,
            rule["balance_sheet"],
            ISSUE,
            tx,
            [int(owner, 16), int(owner, 16), 10**18, qty],
            "0x" + f"{7:064x}",
            "0x" + f"{1 << 128:064x}",
        )
        for i, (block, tx, qty) in enumerate([(13, first, 1), (14, last, 99)])
    ]

    def number(chain, address, signature, block, *args):
        return {
            "asyncManager()": manager,
            "spoke()": spoke,
            "share()": int(v.token.address.hex, 16),
            "shareToken(uint64,bytes16)": int(v.token.address.hex, 16),
            "asset()": int(v.underlying.address.hex, 16),
        }[signature]

    def call(chain, address, signature, block, *args):
        assert address == f"0x{manager:040x}" and signature == "investments(address,address)"
        words = [0] * 10
        words[3], words[5] = 10**18, 100 if block == 12 else 0
        return data(words)

    source = NS(
        prime=p,
        number=number,
        call=call,
        logs=lambda chain, selections: (
            issues if selections[0]["address"] == [rule["balance_sheet"]] else rows
        ),
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 11, 1), end=date(2026, 11, 30)),
    )
    position = NS(balance_at=lambda *args: 1000)
    return source, v, position, config, rows, issues


def test_exact_old_claim_to_new_issuance_preserves_basis_without_revenue_or_cash():
    source, v, position, config, _, _ = fixture()
    flow, proof = collect(source, v, position, config)
    assert flow.empty
    assert proof["share_delta_raw"] == "0"
    migrations = proof["custody_migrations"]["migrations"]
    assert len(migrations) == 1 and migrations[0]["shares_raw"] == "100"
    assert migrations[0]["old_claim_states"][1]["words"][5] == 100
    assert migrations[0]["old_claim_states"][2]["words"][5] == 0


@pytest.mark.parametrize(
    "broken",
    [
        "request_amount",
        "mint_amount",
        "protocol_amount",
        "owner",
        "registry",
        "claim_not_released",
        "claim_preexists",
        "mixed_cash",
        "missing_issuance",
        "duplicate_rule",
        "missing_mint",
    ],
)
def test_migration_requires_complete_independent_protocol_and_inventory_proof(broken):
    source, v, position, config, rows, issues = fixture()
    if broken == "request_amount":
        rows[1] = replace(rows[1], data=rows[1].data[:-64] + f"{101:064x}")
    elif broken == "mint_amount":
        rows[3] = replace(rows[3], data="0x" + f"{98:064x}")
    elif broken == "protocol_amount":
        issues[1] = replace(issues[1], data=issues[1].data[:-64] + f"{98:064x}")
    elif broken == "owner":
        issues[1] = replace(issues[1], data="0x" + f"{1:064x}" * 4)
    elif broken == "registry":
        number = source.number
        source.number = lambda chain, address, sig, block, *args: (
            1 if sig.startswith("shareToken") else number(chain, address, sig, block, *args)
        )
    elif broken in ("claim_not_released", "claim_preexists"):
        call = source.call

        def changed(chain, address, sig, block, *args):
            raw = call(chain, address, sig, block, *args)
            if block == (14 if broken == "claim_not_released" else 10):
                raw = raw[: 2 + 5 * 64] + f"{100:064x}" + raw[2 + 6 * 64 :]
            return raw

        source.call = changed
    elif broken == "mixed_cash":
        rows.append(replace(rows[2], address=v.underlying.address.hex, log_index=30))
    elif broken == "missing_issuance":
        issues.pop()
    elif broken == "duplicate_rule":
        config["centrifuge_custody_migrations"][v.id] *= 2
    else:
        rows.pop()
    with pytest.raises(ValueError):
        collect(source, v, position, config)


def test_request_before_migration_is_still_a_pending_claim_without_future_reads():
    source, v, position, config, rows, _ = fixture()
    del rows[2:]
    position.balance_at = lambda *args: 1000 if args[-1] == 10 else 900
    logs = source.logs

    def no_future(chain, selections):
        assert selections[0]["address"] != [
            config["centrifuge_custody_migrations"][v.id][0]["balance_sheet"]
        ]
        return logs(chain, selections)

    source.logs = no_future
    source.call = lambda *args: pytest.fail("A future migration must not read claim state")
    flow, proof = collect(source, v, position, config)
    assert flow.empty
    assert proof["share_delta_raw"] == "-100"
    assert proof["custody_migrations"]["migrations"] == []
