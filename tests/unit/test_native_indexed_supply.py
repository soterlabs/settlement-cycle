"""Floor/ceil token math must reproduce actual scaled holdings, not use tolerance."""

from dataclasses import make_dataclass
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from settle.domain.config import load_prime_by_id
from settle.revenue.entity.indexed_supply import RAY, SUPPLY, collect
from settle.revenue.spark_onchain import topic
from settle.revenue.spark_reconciliation import MINT_T0


def fixture():
    prime = load_prime_by_id("grove")
    venue = next(v for v in prime.venues if v.id == "E3")
    states = {
        0: (101, RAY * 1005 // 1000),
        4: (101, RAY * 1009 // 1000),
        5: (121, RAY * 101 // 100),
        10: (121, RAY * 103 // 100),
    }
    fields = dict(
        block_number=5,
        log_index=1,
        address=venue.token.address.hex,
        topic0=MINT_T0,
        topic1=topic(prime.alm[venue.chain].hex),
        topic2=topic(prime.alm[venue.chain].hex),
        topic3=None,
        data="0x" + f"{22:064x}{1:064x}{states[5][1]:064x}",
        transaction_hash="0x" + "a" * 64,
    )
    Log = make_dataclass("Log", [(key, object) for key in fields])
    events = [
        Log(**fields),
        Log(
            **{
                **fields,
                "address": f"0x{99:040x}",
                "log_index": 2,
                "topic0": SUPPLY,
                "topic1": topic(venue.underlying.address.hex),
                "topic3": "0x" + "0" * 64,
                "data": "0x" + f"{int(prime.alm[venue.chain].hex, 16):064x}{21:064x}",
            }
        ),
    ]

    def number(chain, token, signature, block, *args):
        if signature == "POOL()":
            return 99
        if signature == "UNDERLYING_ASSET_ADDRESS()":
            return int(venue.underlying.address.hex, 16)
        q, index = states[block]
        return {
            "scaledBalanceOf(address)": q,
            "getReserveNormalizedIncome(address)": index,
            "balanceOf(address)": q * index // RAY,
        }[signature]

    source = NS(
        prime=prime,
        opening_pins={"ethereum": 0},
        closing_pins={"ethereum": 10},
        logs=lambda *a: events,
        code=lambda *a: "0xabc",
        number=number,
    )
    return source, venue, states, events


def test_floor_supply_uses_actual_cash_and_exact_scaled_boundary_proofs():
    source, venue, _, _ = fixture()
    result = collect(source, venue)
    # Actual deposit is 21 raw units; its issued claim is 20 after rounding.
    # Treating the claim increment as principal would hide the one-unit loss.
    assert D(result["reconciliation"]["net_capital_units"]) == D(21) / 10**18
    assert D(result["value"]) == D(2) / 10**18
    assert result["quality"] == "supported"


def test_missing_indexed_mutation_never_becomes_zero_capital():
    source, venue, _, events = fixture()
    events.clear()
    with pytest.raises(ValueError, match="closing shares"):
        collect(source, venue)


def test_incorrect_mint_rounding_cannot_override_observed_scaled_inventory():
    source, venue, _, events = fixture()
    # A 20-unit deposit mints 19 scaled units at this index, not the 20
    # independently observed by the historical balance reads.
    raw = events[1].data
    events[1].data = raw[:-64] + f"{20:064x}"
    with pytest.raises(ValueError, match="actual block shares"):
        collect(source, venue)


def test_a_one_wei_claim_mismatch_still_fails_the_reviewed_floor_model():
    source, venue, _, _ = fixture()
    original = source.number
    source.number = lambda c, t, s, b, *a: original(c, t, s, b, *a) + (s == "balanceOf(address)")
    with pytest.raises(ValueError, match="floor-claim model"):
        collect(source, venue)
