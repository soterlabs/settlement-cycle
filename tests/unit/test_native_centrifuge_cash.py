"""A rounded fulfilment event must not override actual owned share inventory."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from settle.domain.config import load_prime_by_id
from settle.extract.hypersync import LogRow
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.normalize.allocation_async_vaults import REDEEM_REQUEST
from settle.normalize.sources.hypersync_venue_events import WITHDRAW
from settle.revenue.entity.centrifuge_cash import collect
from settle.revenue.spark_onchain import topic


def fixture():
    prime = load_prime_by_id("grove")
    venue = next(v for v in prime.venues if v.id == "E8")
    owner = topic((venue.holder_override or prime.alm[venue.chain]).hex)
    escrow = topic("0x" + "a" * 40)
    day = date(2026, 1, 7)
    fields = dict(
        block_number=11,
        log_index=1,
        block_time=int(datetime(2026, 1, 7, tzinfo=UTC).timestamp()),
        address=venue.centrifuge_vault.hex,
        topic0=WITHDRAW,
        topic1=owner,
        topic2=owner,
        topic3=owner,
        data="0x" + f"{108 * 10**6:064x}{101:064x}",
        transaction_hash="0x" + "1" * 64,
    )
    rows = [
        LogRow(**fields),
        LogRow(
            **{
                **fields,
                "log_index": 2,
                "address": venue.token.address.hex,
                "topic0": TRANSFER_TOPIC0,
                "topic2": escrow,
                "topic3": None,
                "data": "0x" + f"{100:064x}",
            }
        ),
        LogRow(
            **{
                **fields,
                "log_index": 3,
                "address": venue.underlying.address.hex,
                "topic0": TRANSFER_TOPIC0,
                "topic1": escrow,
                "topic3": None,
                "data": "0x" + f"{108 * 10**6:064x}",
            }
        ),
    ]
    source = NS(
        prime=prime,
        logs=lambda *args: rows,
        opening_pins={"ethereum": 10},
        closing_pins={"ethereum": 20},
        period=NS(start=date(2026, 1, 1), end=date(2026, 1, 31)),
    )
    balances = NS(balance_at=lambda *args: 1000 if args[-1] == 10 else 900)
    return source, venue, balances, rows, day


def test_actual_shares_and_exact_cash_supersede_rounded_event_share_metadata():
    source, venue, balances, rows, day = fixture()
    flow, proof = collect(source, venue, balances)
    assert flow.iloc[0]["block_date"] == day
    assert flow.iloc[0]["daily_inflow"] == Decimal(-108)
    assert flow.iloc[0]["daily_assets_out"] == Decimal(108)
    assert flow.iloc[0]["daily_net_shares_raw"] == -100
    assert proof["share_delta_raw"] == "-100"
    assert proof["collections"][0]["declared_shares_raw"] == "101"
    assert proof["share_movements"][0]["transferred_shares_raw"] == "100"
    # Duplicate query matches must not duplicate capital.
    rows.append(rows[0])
    repeated, _ = collect(source, venue, balances)
    assert repeated.iloc[0]["daily_inflow"] == Decimal(-108)


@pytest.mark.parametrize("broken", ["cash", "shares", "owner", "block", "missing_cash"])
def test_unproved_capital_cannot_become_income(broken):
    source, venue, balances, rows, _ = fixture()
    if broken == "cash":
        rows[2] = replace(rows[2], data="0x" + f"{109 * 10**6:064x}")
    elif broken == "shares":
        balances.balance_at = lambda *args: 1000 if args[-1] == 10 else 899
    elif broken == "owner":
        rows[0] = replace(rows[0], topic3=topic("0x" + "b" * 40))
    elif broken == "block":
        rows[0] = replace(rows[0], block_number=21)
    else:
        rows.pop()
    with pytest.raises(ValueError):
        collect(source, venue, balances)


def test_unrelated_cash_is_not_capital_but_unexplained_share_movement_is_rejected():
    source, venue, balances, rows, _ = fixture()
    unrelated = replace(rows[2], log_index=4, transaction_hash="0x" + "2" * 64)
    rows.append(unrelated)
    flow, _ = collect(source, venue, balances)
    assert flow.iloc[0]["daily_inflow"] == -108
    rows.append(replace(rows[1], log_index=5, transaction_hash=unrelated.transaction_hash))
    with pytest.raises(ValueError, match="matching collection events"):
        collect(source, venue, balances)


def test_empty_capture_needs_zero_inventory_change():
    source, venue, balances, rows, _ = fixture()
    rows.clear()
    with pytest.raises(ValueError, match="reconcile owned balances"):
        collect(source, venue, balances)
    balances.balance_at = lambda *args: 1000
    flow, proof = collect(source, venue, balances)
    assert flow.empty and proof["collections"] == []


def test_zero_asset_zero_share_noop_claim_does_not_invalidate_real_collections():
    source, venue, balances, rows, _ = fixture()
    rows.append(replace(rows[0], log_index=9, data="0x" + "0" * 128))
    flow, _ = collect(source, venue, balances)
    assert flow.iloc[-1]["cum_inflow"] == -108


def test_batched_other_venue_cash_and_redeployment_are_not_netted_into_collection():
    source, venue, balances, rows, _ = fixture()
    rows.extend(
        [
            replace(rows[2], log_index=4, data="0x" + f"{3 * 10**6:064x}"),
            replace(
                rows[2],
                log_index=5,
                topic1=rows[2].topic2,
                topic2=rows[2].topic1,
                data="0x" + f"{111 * 10**6:064x}",
            ),
        ]
    )
    flow, proof = collect(source, venue, balances)
    assert flow.iloc[0]["daily_inflow"] == -108
    assert proof["collections"][0]["cash_transfer_log_indices"] == [3]


def test_ambiguous_equal_cash_legs_cannot_be_guessed():
    source, venue, balances, rows, _ = fixture()
    rows.append(replace(rows[2], log_index=4))
    with pytest.raises(ValueError, match="unambiguous"):
        collect(source, venue, balances)


def test_redemption_request_and_later_collection_are_not_assumed_same_transaction():
    source, venue, balances, rows, _ = fixture()
    request_tx = "0x" + "3" * 64
    rows[1] = replace(rows[1], transaction_hash=request_tx)
    rows.append(
        replace(
            rows[0],
            log_index=4,
            topic0=REDEEM_REQUEST,
            topic3="0x" + "0" * 64,
            transaction_hash=request_tx,
            data="0x" + f"{int(rows[0].topic1, 16):064x}{100:064x}",
        )
    )
    flow, proof = collect(source, venue, balances)
    assert flow.iloc[0]["daily_inflow"] == -108
    assert proof["collections"][0]["collection_tx_share_movement_raw"] == "0"
    assert proof["share_movements"][0]["requested_shares_raw"] == "100"
    rows[-1] = replace(rows[-1], data="0x" + f"{int(rows[0].topic1, 16):064x}{101:064x}")
    with pytest.raises(ValueError, match="requested shares"):
        collect(source, venue, balances)
