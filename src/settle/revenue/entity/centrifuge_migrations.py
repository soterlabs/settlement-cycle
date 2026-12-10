"""Prove reviewed custody migrations from old claims to new issued shares.

Transaction identities scope an accounting transfer, never an amount. New shares
must be minted by the registered V3 balance sheet for the same share token, and
the old manager must release precisely the requested claim. There is no cash,
new capital, or token-award income in this custody transition.
"""

from datetime import UTC, datetime

from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.sources.hypersync_venue_events import uint_words
from ..spark_onchain import keccak256, topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest

ISSUE = "0x" + keccak256(b"Issue(uint64,bytes16,address,address,uint128,uint128)").hex()


def collect(source, venue, rows, shares, cash, requests, config):
    rules = (config or {}).get("centrifuge_custody_migrations", {}).get(venue.id, [])
    covered, proofs = set(), []
    chain = str(venue.chain)
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who, zero = topic(owner.hex), "0x" + "0" * 64
    vault, token = venue.centrifuge_vault.hex, venue.token.address.hex
    for rule in rules:
        txs = rule["issue_transactions"]
        if not any((tx, 1) in shares for tx in txs):
            continue
        if (
            config["prime"] != "grove"
            or venue.id != "E8"
            or chain != "ethereum"
            or not txs
            or len(set(txs)) != len(txs)
            or rule.get("basis") != "old_pending_redemption_to_same_token_v3_issuance"
            or any((tx, 1) not in shares or (tx, -1) in shares for tx in txs)
            or any(cash[tx, sign] for tx in txs for sign in (-1, 1))
            or any((tx, 1) in covered for tx in txs)
        ):
            raise ValueError("Incomplete or unreviewed Centrifuge custody migration")
        issue_rows = unique(
            source.logs(chain, [dict(address=[rule["balance_sheet"]], topics=[[ISSUE]])])
        )
        issue_rows = [r for r in issue_rows if r.transaction_hash in txs]
        if len(issue_rows) != len(txs) or {r.transaction_hash for r in issue_rows} != set(txs):
            raise ValueError("Migration lacks unique protocol issuance events")
        total, pool_class, blocks = 0, set(), []
        for r in issue_rows:
            day = datetime.fromtimestamp(r.block_time, UTC).date()
            if (
                r.address != rule["balance_sheet"]
                or r.topic0 != ISSUE
                or not source.opening_pins[chain] < r.block_number <= source.closing_pins[chain]
                or not source.period.start <= day <= source.period.end
                or r.topic1 is None
                or r.topic2 is None
                or int(r.topic1, 16) >= 2**64
                or int(r.topic2, 16) % 2**128
            ):
                raise ValueError("Unpinned or malformed migration issuance")
            caller, receiver, price, quantity = uint_words(r.data, 4)
            if not (
                0 < caller < 2**160
                and receiver == int(owner.hex, 16)
                and 0 < price < 2**128
                and 0 < quantity < 2**128
            ):
                raise ValueError("Migration issuance is not owned or has invalid units")
            minted = [
                m
                for m in rows
                if m.transaction_hash == r.transaction_hash
                and m.address == token
                and m.topic0 == TRANSFER_TOPIC0
            ]
            if (
                len(minted) != 1
                or minted[0].topic1 != zero
                or minted[0].topic2 != who
                or minted[0].block_number != r.block_number
                or minted[0].block_time != r.block_time
                or uint_words(minted[0].data, 1)[0] != quantity
                or shares[r.transaction_hash, 1] != quantity
            ):
                raise ValueError("Migration issuance differs from actual owned share mint")
            spoke = source.number(chain, rule["balance_sheet"], "spoke()", r.block_number)
            if not 0 < spoke < 2**160 or source.number(
                chain,
                f"0x{spoke:040x}",
                "shareToken(uint64,bytes16)",
                r.block_number,
                int(r.topic1, 16),
                int(r.topic2, 16),
            ) != int(token, 16):
                raise ValueError("Migration protocol registry identifies a different share token")
            pool_class.add((r.topic1, r.topic2))
            blocks.append(r.block_number)
            total += quantity
        request = rule["request_transaction"]
        request_rows = [r for r in rows if r.transaction_hash == request and r.address == vault]
        if len(pool_class) != 1 or requests[request, -1] != total or not request_rows:
            raise ValueError("Migration does not return the exact requested owned shares")
        request_block = min(r.block_number for r in request_rows)
        first, last = min(blocks), max(blocks)
        if request_block >= first:
            raise ValueError("Migration issuance precedes its custody request")
        manager = source.number(chain, vault, "asyncManager()", first - 1)
        if not 0 < manager < 2**160:
            raise ValueError("Migration has no valid old claim manager")
        states = []
        for block in (request_block - 1, first - 1, last):
            if source.number(chain, vault, "asyncManager()", block) != manager:
                raise ValueError("Migration old manager changed during the proof window")
            if source.number(chain, vault, "share()", block) != int(token, 16) or source.number(
                chain, vault, "asset()", block
            ) != int(venue.underlying.address.hex, 16):
                raise ValueError("Migration old vault identity differs from its owned position")
            words = uint_words(
                source.call(
                    chain,
                    f"0x{manager:040x}",
                    "investments(address,address)",
                    block,
                    int(vault, 16),
                    int(owner.hex, 16),
                ),
                10,
            )
            if any(n >= 2**128 for n in words[:8]) or any(n not in (0, 1) for n in words[8:]):
                raise ValueError("Invalid migration old claim state")
            states.append(dict(block=block, words=words))
        for index, state in enumerate(states):
            words = state["words"]
            if any(words[i] for i in (0, 1, 4, 6, 7, 8, 9)) or words[5] != (
                total if index == 1 else 0
            ):
                raise ValueError("Migration claim was not exclusively created and released")
        covered.update((tx, 1) for tx in txs)
        proofs.append(
            dict(
                basis=rule["basis"],
                request_transaction=request,
                balance_sheet=rule["balance_sheet"],
                old_manager=f"0x{manager:040x}",
                shares_raw=str(total),
                issuance_events=canonical(issue_rows),
                old_claim_states=states,
            )
        )
    proof = dict(migrations=proofs)
    proof["evidence_hash"] = digest(proof)
    return covered, proof
