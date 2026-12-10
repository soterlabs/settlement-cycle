"""Curve capital from owned LP mints/burns and actual underlying liquidity cash.

Pool swaps with no LP change are not position capital. Batches that mix liquidity
and opposite-direction pool cash require explicit attribution, not netting.
Only two registered par-stable underlyings are supported by this adapter.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from ...domain.sky_tokens import KNOWN_PAR_STABLES_ETHEREUM
from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.sources.hypersync_venue_events import uint_words
from ..spark_onchain import keccak256, topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest

ADD = "0x" + keccak256(b"AddLiquidity(address,uint256[],uint256[],uint256,uint256)").hex()
REMOVE = "0x" + keccak256(b"RemoveLiquidity(address,uint256[],uint256[],uint256)").hex()


def liquidity_amounts(row):
    """The observed two-coin NG ABI, including checked dynamic-array bounds."""
    words = uint_words(row.data, len(row.data[2:]) // 64)
    head = 4 if row.topic0 == ADD else 3
    if (
        row.topic0 not in (ADD, REMOVE)
        or len(words) < head + 4
        or words[:2] != [head * 32, (head + 3) * 32]
        or words[head] != 2
        or words[head + 3] not in (0, 2)
        or len(words) != head + 4 + words[head + 3]
    ):
        raise ValueError("Unsupported Curve liquidity event ABI")
    return words[head + 1 : head + 3]


def collect(source, venue, position_source, pool_source, config):
    chain, pool = str(venue.chain), venue.token.address.hex
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who, zero = topic(owner.hex), "0x" + "0" * 64
    if chain != "ethereum" or venue.lp_kind != "curve_stableswap":
        raise ValueError("Exact Curve cash requires the registered Ethereum stable pool")
    lo, hi = source.opening_pins[chain], source.closing_pins[chain]
    shares = unique(
        source.logs(
            chain,
            [
                dict(address=[pool], topics=[[TRANSFER_TOPIC0], [who]]),
                dict(address=[pool], topics=[[TRANSFER_TOPIC0], [], [who]]),
            ],
        )
    )
    opening, closing = [
        position_source.balance_at(chain, venue.token.address.value, owner.value, b)
        for b in (lo, hi)
    ]
    if source.code(chain, pool, hi) == "0x":
        if shares or opening or closing:
            raise ValueError("Curve history exists but the pool cannot be read")
        empty = pd.DataFrame(columns=["block_date", "daily_inflow", "cum_inflow"])
        return empty, dict(
            method="not_deployed_no_owned_history", cash=[], evidence_hash=digest([])
        )
    state = pool_source.read_pool(chain, venue.token.address.value, hi)
    if len(state.coins) != 2 or len(set(c.value for c in state.coins)) != 2:
        raise ValueError("Exact Curve liquidity requires two distinct underlying coins")
    decimals = {}
    for coin in state.coins:
        entry = KNOWN_PAR_STABLES_ETHEREUM.get(coin.value)
        if entry is None or source.number(chain, coin.hex, "decimals()", hi) != entry[1]:
            raise ValueError("Curve underlying is not a verified par-stable token")
        decimals[coin.hex] = entry[1]
    if source.number(chain, pool, "decimals()", hi) != venue.token.decimals:
        raise ValueError("Curve LP decimals differ from chain")
    cash = unique(
        source.logs(
            chain,
            [
                dict(address=sorted(decimals), topics=[[TRANSFER_TOPIC0], [who], [topic(pool)]]),
                dict(address=sorted(decimals), topics=[[TRANSFER_TOPIC0], [topic(pool)], [who]]),
            ],
        )
    )
    minted, burned, days, blocks = Counter(), Counter(), {}, {}

    def checked(r):
        day = datetime.fromtimestamp(r.block_time, UTC).date()
        if (
            not r.transaction_hash
            or not lo < r.block_number <= hi
            or not source.period.start <= day <= source.period.end
        ):
            raise ValueError("Unpinned Curve liquidity evidence")
        if r.transaction_hash in days and (
            days[r.transaction_hash] != day or blocks[r.transaction_hash] != r.block_number
        ):
            raise ValueError("Inconsistent Curve transaction identity")
        days[r.transaction_hash], blocks[r.transaction_hash] = day, r.block_number

    for r in shares:
        checked(r)
        if r.address != pool:
            raise ValueError("Unexpected Curve LP evidence")
        if r.topic0 == TRANSFER_TOPIC0:
            quantity = uint_words(r.data, 1)[0]
            if not quantity or r.topic1 == r.topic2:
                continue
            if r.topic1 == zero and r.topic2 == who:
                minted[r.transaction_hash] += quantity
            elif r.topic1 == who and r.topic2 == zero:
                burned[r.transaction_hash] += quantity
            else:
                raise ValueError("Direct Curve LP transfers need a separate capital-basis adapter")
        else:
            raise ValueError("Unexpected Curve liquidity event")
    if closing - opening != sum(minted.values()) - sum(burned.values()):
        raise ValueError("Curve LP events do not reconcile owned share balances")
    movement_sides = {tx: {1} for tx in minted}
    for tx in burned:
        movement_sides.setdefault(tx, set()).add(-1)
    if any(len(side) != 1 for side in movement_sides.values()):
        raise ValueError("Mixed Curve LP mints/burns need explicit transaction attribution")
    markers = unique(source.logs(chain, [dict(address=[pool], topics=[[ADD, REMOVE], [who]])]))
    declared = {}
    for r in markers:
        checked(r)
        side = 1 if r.topic0 == ADD else -1
        if (
            r.address != pool
            or r.topic1 != who
            or r.topic0 not in (ADD, REMOVE)
            or movement_sides.get(r.transaction_hash) != {side}
            or r.transaction_hash in declared
        ):
            raise ValueError("Curve liquidity marker does not uniquely match owned LP changes")
        declared[r.transaction_hash] = {
            coin.hex: side * quantity
            for coin, quantity in zip(state.coins, liquidity_amounts(r), strict=True)
        }
    if set(declared) != set(movement_sides):
        raise ValueError("Owned Curve LP changes lack supported liquidity events")
    daily, paid, used = defaultdict(Decimal), set(), []
    actual = {tx: Counter() for tx in movement_sides}
    for r in cash:
        checked(r)
        if r.address not in decimals or r.topic0 != TRANSFER_TOPIC0:
            raise ValueError("Unexpected Curve underlying cash")
        if r.transaction_hash not in movement_sides:
            continue  # An owned swap is outside the LP capital account.
        sign = (
            1
            if r.topic1 == who and r.topic2 == topic(pool)
            else -1
            if r.topic1 == topic(pool) and r.topic2 == who
            else 0
        )
        if sign not in movement_sides[r.transaction_hash]:
            raise ValueError(
                "Curve liquidity mixed with opposite cash requires explicit attribution"
            )
        quantity = uint_words(r.data, 1)[0]
        if quantity:
            actual[r.transaction_hash][r.address] += sign * quantity
            daily[days[r.transaction_hash]] += sign * Decimal(quantity) / 10 ** decimals[r.address]
            paid.add(r.transaction_hash)
            used.append(r)
    if paid != set(movement_sides):
        raise ValueError("Owned Curve LP changes lack actual underlying liquidity cash")
    if any(dict(actual[tx]) != {k: v for k, v in declared[tx].items() if v} for tx in actual):
        raise ValueError("Curve liquidity amounts differ from actual owned underlying cash")
    flow = pd.DataFrame(
        [dict(block_date=d, daily_inflow=v) for d, v in sorted(daily.items())],
        columns=["block_date", "daily_inflow"],
    )
    flow["cum_inflow"] = flow["daily_inflow"].cumsum()
    proof = dict(
        method="owned_LP_inventory_and_actual_liquidity_cash",
        chain=chain,
        owner=owner.hex,
        cash_tokens=[
            c.hex
            for c in state.coins
            if c.hex in config["tokens"][chain] and config["tokens"][chain][c.hex]["cash"]
        ],
        opening_shares_raw=str(opening),
        closing_shares_raw=str(closing),
        cash=canonical(used),
        source_events_hash=digest(canonical([*shares, *cash, *markers])),
    )
    proof["evidence_hash"] = digest(proof)
    return flow, proof


def classifications(native):
    result = {}
    for fact in (native or {}).get("positions", {}).values():
        proof = fact.get("evidence", {}).get("reconstruction", {}).get("curve_liquidity_cash")
        if proof is None or proof["method"] == "not_deployed_no_owned_history":
            continue
        if proof["evidence_hash"] != digest(
            {k: v for k, v in proof.items() if k != "evidence_hash"}
        ):
            raise ValueError("Curve liquidity evidence hash differs")
        for r in proof["cash"]:
            if r["address"] not in proof["cash_tokens"]:
                continue
            key = f"{proof['chain']}:{r['transaction_hash']}:{r['log_index']}"
            if key in result:
                raise ValueError("Curve liquidity cash cannot be classified twice")
            decimals = KNOWN_PAR_STABLES_ETHEREUM[bytes.fromhex(r["address"][2:])][1]
            quantity = Decimal(uint_words(r["data"], 1)[0]) / 10**decimals
            result[key] = dict(
                token=r["address"],
                amount=quantity if r["topic2"] == topic(proof["owner"]) else -quantity,
            )
    return result
