"""RLUSD conversion results from actual cash and reviewed native event links.

Reuses settlement-cycle's reviewed Ripple transaction groups, not a financial
statement amount. Atomic swaps pair only opposite owned cash/coin movements
with the registered converter. Unfinished/unreviewed cross-transaction claims
remain unavailable; no nearest-payment or future-cutoff inference is allowed.
"""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from ...compute.grove_rlusd_conversions import GROUPS, HOLDER, RLUSD, USDC, WALLET
from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.sources.hypersync_venue_events import uint_words
from ..spark_onchain import topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest


def correct(source, venue, flows, config):
    rule = config.get("coin_cash_conversions", {}).get(venue.id)
    if rule is None:
        return flows, None
    chain = str(venue.chain)
    owner = venue.holder_override or source.prime.alm[venue.chain]
    atomic = "0xd001ae433f254283fece51d4acce8c53263aa186"
    if (
        config["prime"] != "grove"
        or venue.id != "E13"
        or chain != "ethereum"
        or owner.hex != HOLDER
        or venue.token.address.hex != RLUSD
        or rule != "native_reviewed_ripple_and_atomic_rlusd_cash_v1"
    ):
        raise ValueError("Unreviewed coin/cash reporting conversion scope")
    meta = config["tokens"][chain]
    if meta[RLUSD]["cash"] is not False or meta[USDC]["cash"] is not True:
        raise ValueError("Conversion cash and allocation roles differ")
    for token in (RLUSD, USDC):
        if (
            source.number(chain, token, "decimals()", source.closing_pins[chain])
            != meta[token]["decimals"]
        ):
            raise ValueError("Conversion decimals differ from chain")
    who, parties = topic(HOLDER), [topic(atomic), topic(WALLET)]
    rows = unique(
        source.logs(
            chain,
            [
                dict(address=[RLUSD, USDC], topics=[[TRANSFER_TOPIC0], [who], parties]),
                dict(address=[RLUSD, USDC], topics=[[TRANSFER_TOPIC0], parties, [who]]),
            ],
        )
    )
    by_tx, days = defaultdict(list), {}
    for r in rows:
        day = datetime.fromtimestamp(r.block_time, UTC).date()
        if (
            not r.transaction_hash
            or r.address not in (RLUSD, USDC)
            or r.topic0 != TRANSFER_TOPIC0
            or not source.opening_pins[chain] < r.block_number <= source.closing_pins[chain]
            or not source.period.start <= day <= source.period.end
            or not (
                (r.topic1 == who and r.topic2 in parties)
                or (r.topic2 == who and r.topic1 in parties)
            )
        ):
            raise ValueError("Invalid owned conversion evidence")
        if r.transaction_hash in days and days[r.transaction_hash] != day:
            raise ValueError("Inconsistent conversion transaction date")
        days[r.transaction_hash] = day
        if uint_words(r.data, 1)[0]:
            by_tx[r.transaction_hash].append(r)
    daily = defaultdict(Decimal)
    for r in flows.to_dict("records"):
        daily[r["block_date"]] += Decimal(str(r["daily_inflow"]))
    covered, operations = set(), []

    def amount(r):
        return Decimal(uint_words(r.data, 1)[0]) / 10 ** meta[r.address]["decimals"]

    def finish(events, method):
        if covered & {(r.block_number, r.log_index) for r in events}:
            raise ValueError("Conversion evidence cannot be consumed twice")
        totals = {token: Decimal(0) for token in (RLUSD, USDC)}
        for r in events:
            totals[r.address] += amount(r) * (1 if r.topic2 == who else -1)
        difference = totals[RLUSD] + totals[USDC]
        day = max(days[r.transaction_hash] for r in events)
        daily[day] -= difference  # Replace par coin capital with actual cash consideration.
        operations.append(
            dict(
                method=method,
                events=canonical(events),
                net_coin=str(totals[RLUSD]),
                net_cash=str(totals[USDC]),
                revenue=str(difference),
                date=str(day),
            )
        )
        covered.update((r.block_number, r.log_index) for r in events)

    for events in by_tx.values():
        selected = [r for r in events if topic(atomic) in (r.topic1, r.topic2)]
        if not selected:
            continue
        sides = {
            token: {1 if r.topic2 == who else -1 for r in selected if r.address == token}
            for token in (RLUSD, USDC)
        }
        if len(sides[RLUSD]) != 1 or len(sides[USDC]) != 1 or sides[RLUSD] == sides[USDC]:
            raise ValueError("Atomic conversion lacks opposite gross owned cash/coin legs")
        finish(selected, "same_transaction_registered_converter")
    for payments, receipts, same_token in GROUPS:
        specs = [(tx, block, value, RLUSD, -1) for tx, block, value in payments]
        specs += [
            (tx, block, value, RLUSD if same_token else USDC, 1) for tx, block, value in receipts
        ]
        present = [
            r
            for tx, *_ in specs
            for r in by_tx.get(tx, [])
            if topic(WALLET) in (r.topic1, r.topic2)
        ]
        if not present:
            continue
        selected = []
        for tx, block, value, token, sign in specs:
            matches = [
                r
                for r in present
                if r.transaction_hash == tx
                and r.address == token
                and r.block_number == block
                and amount(r) == value
                and (r.topic2 == who) == (sign == 1)
            ]
            if len(matches) != 1:
                raise ValueError(
                    "Reviewed conversion is incomplete or differs from its owned event links"
                )
            selected += matches
        if len(selected) != len(present):
            raise ValueError("Unexpected extra movement in reviewed issuer conversion")
        finish(selected, "existing_reviewed_ripple_transaction_group")
    if covered != {(r.block_number, r.log_index) for events in by_tx.values() for r in events}:
        raise ValueError("Unreviewed issuer conversion needs an explicit event link")
    result = pd.DataFrame(
        [dict(block_date=d, daily_inflow=v) for d, v in sorted(daily.items())],
        columns=["block_date", "daily_inflow"],
    )
    result["cum_inflow"] = result["daily_inflow"].cumsum()
    proof = dict(operations=operations, reviewed_links_hash=digest(canonical(GROUPS)))
    proof["evidence_hash"] = digest(proof)
    return result, proof


def classifications(native):
    result = {}
    for fact in (native or {}).get("positions", {}).values():
        proof = fact.get("evidence", {}).get("reconstruction", {}).get("coin_cash_conversions")
        if proof is None:
            continue
        if proof["evidence_hash"] != digest(
            {k: v for k, v in proof.items() if k != "evidence_hash"}
        ):
            raise ValueError("Coin/cash conversion evidence hash differs")
        for operation in proof["operations"]:
            for r in operation["events"]:
                if r["address"] != USDC:
                    continue
                key = f"ethereum:{r['transaction_hash']}:{r['log_index']}"
                if key in result:
                    raise ValueError("Conversion cash cannot be classified twice")
                value = Decimal(uint_words(r["data"], 1)[0]) / 10**6
                result[key] = dict(
                    token=USDC, amount=value if r["topic2"] == topic(HOLDER) else -value
                )
    return result
