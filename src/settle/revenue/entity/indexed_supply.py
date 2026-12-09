"""Indexed supply from actual block-level scaled mutations and floor claims.

Aave's newer token math floors balances and changes mint/burn rounding. Reading
scaled balances at mutation blocks avoids reverse-engineering quantities using
the older half-up division. Same-block mutations must share one proved index.
Only reviewed par-stable underlyings are supported by this adapter.
"""

from collections import defaultdict

from ...extract._keccak import keccak256
from ...normalize.prices import par_stable_price
from ..spark_onchain import topic
from ..spark_reconciliation import BT_T0, BURN_T0, MINT_T0, claim_bridge, unique

RAY = 10**27
SUPPLY = "0x" + keccak256(b"Supply(address,address,address,uint256,uint16)").hex()
WITHDRAW = "0x" + keccak256(b"Withdraw(address,address,address,uint256)").hex()


def collect(source, venue):
    chain, token = str(venue.chain), venue.token.address.hex
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who = topic(owner.hex)
    par = par_stable_price(venue.underlying)
    if par != 1:
        raise ValueError("Indexed floor-claim adapter requires a par-stable underlying")
    lo, hi = source.opening_pins[chain], source.closing_pins[chain]
    if source.code(chain, token, hi) == "0x":
        raise ValueError("Undeployed indexed token requires explicit activation evidence")
    pool = f"0x{source.number(chain, token, 'POOL()', hi):040x}"
    if source.number(chain, token, "UNDERLYING_ASSET_ADDRESS()", hi) != int(
        venue.underlying.address.hex, 16
    ):
        raise ValueError("Indexed token underlying differs from reporting configuration")

    def state(block):
        if source.code(chain, token, block) == "0x":
            return dict(block=block, scaled=0, index=0, claim=0)
        quantity = source.number(
            chain, token, "scaledBalanceOf(address)", block, int(owner.hex, 16)
        )
        index = source.number(
            chain,
            pool,
            "getReserveNormalizedIncome(address)",
            block,
            int(venue.underlying.address.hex, 16),
        )
        claim = source.number(chain, token, "balanceOf(address)", block, int(owner.hex, 16))
        if index <= 0 or claim != quantity * index // RAY:
            raise ValueError("Indexed balance does not match the reviewed floor-claim model")
        return dict(block=block, scaled=quantity, index=index, claim=claim)

    rows = unique(
        source.logs(
            chain,
            [
                {"address": [token], "topics": [[MINT_T0], [], [who]]},
                {"address": [token], "topics": [[BURN_T0, BT_T0], [who]]},
                {"address": [token], "topics": [[BT_T0], [], [who]]},
                {
                    "address": [pool],
                    "topics": [[SUPPLY, WITHDRAW], [topic(venue.underlying.address.hex)], [who]],
                },
            ],
        )
    )
    grouped = defaultdict(list)
    for r in rows:
        if not lo < r.block_number <= hi or not r.transaction_hash:
            raise ValueError("Unpinned indexed mutation")
        grouped[r.block_number].append(r)
    opening, closing = state(lo), state(hi)
    previous = opening["scaled"]
    capital, proof = 0, []
    for block, mutations in sorted(grouped.items()):
        before, after = state(block - 1), state(block)
        if before["scaled"] != previous:
            raise ValueError("Indexed mutation history misses owned capital")
        quantity, delta = before["scaled"], 0
        economic_txs = {
            r.transaction_hash for r in mutations if r.topic0 in {SUPPLY, WITHDRAW, BT_T0}
        }
        indexed_txs = {
            r.transaction_hash
            for r in mutations
            if r.address == token and r.topic0 in {MINT_T0, BURN_T0, BT_T0}
        }
        if economic_txs != indexed_txs:
            raise ValueError(
                "Indexed mutations and pool capital events do not match by transaction"
            )
        for r in mutations:
            raw = r.data.removeprefix("0x")
            words = 2 if r.topic0 in {BT_T0, SUPPLY} else 1 if r.topic0 == WITHDRAW else 3
            if len(raw) != words * 64:
                raise ValueError("Malformed indexed mutation event")
            index = after["index"]
            if r.address == token and int(raw[-64:], 16) != index:
                raise ValueError("Same-block indexed mutations disagree with pinned pool index")
            data = [int(raw[i : i + 64], 16) for i in range(0, len(raw), 64)]
            if r.address == pool and r.topic0 == SUPPLY and r.topic2 == who:
                # Mint value minus balanceIncrease can differ from actual cash
                # by one raw unit. Pool Supply gives the real principal.
                cash = data[1]
                scaled = cash * RAY // index
                delta += cash
            elif r.address == pool and r.topic0 == WITHDRAW and r.topic2 == who:
                cash = data[0]
                scaled = -((cash * RAY + index - 1) // index)
                delta -= cash
            elif r.topic0 == BT_T0 and (r.topic1 == who or r.topic2 == who):
                scaled = data[0] * ((r.topic2 == who) - (r.topic1 == who))
                delta += (quantity + scaled) * index // RAY - quantity * index // RAY
            elif (r.topic0 == MINT_T0 and r.topic2 == who) or (
                r.topic0 == BURN_T0 and r.topic1 == who
            ):
                continue  # Index witness; pool events provide actual capital.
            else:
                raise ValueError("Indexed mutation does not belong to controlled holder")
            quantity += scaled
            if quantity < 0:
                raise ValueError("Indexed mutation exceeds owned inventory")
        if quantity != after["scaled"]:
            raise ValueError("Indexed floor/ceil event mutations differ from actual block shares")
        capital += delta
        previous = after["scaled"]
        proof.append(dict(before=before, after=after, capital_raw=str(delta)))
    if previous != closing["scaled"]:
        raise ValueError("Indexed mutation history does not bridge closing shares")
    result = claim_bridge(
        opening["claim"],
        closing["claim"],
        capital,
        scale=10**venue.underlying.decimals,
        rows=rows,
        basis="actual_block_scaled_balances_at_authenticated_event_index_floor_claims",
    )
    result["scaled_mutation_proof"] = dict(opening=opening, closing=closing, mutations=proof)
    return result
