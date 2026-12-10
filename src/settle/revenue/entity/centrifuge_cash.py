"""Owned Centrifuge cash collections, reconciled to actual token transfers.

Fulfilment events can round their declared shares differently from the share
token transfer. Inventory therefore comes from Transfer logs, never from a
tolerance or a fabricated reconciliation leg. Actual underlying transfers must
independently corroborate the event's gross cash in the same transaction.
Uncollected issued shares retain the existing asynchronous capital bridge.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.allocation_async_vaults import REDEEM_REQUEST
from ...normalize.prices import par_stable_price
from ...normalize.sources.hypersync_venue_events import DEPOSIT, WITHDRAW, uint_words
from ..spark_onchain import topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest


def collect(source, venue, position_source, config=None):
    chain = str(venue.chain)
    if venue.centrifuge_vault is None or venue.underlying is None:
        raise ValueError("Centrifuge cash requires an explicit vault and underlying")
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who = topic(owner.hex)
    vault, share, asset = (
        venue.centrifuge_vault.hex,
        venue.token.address.hex,
        venue.underlying.address.hex,
    )
    if share == asset:
        raise ValueError("Centrifuge share and underlying must be distinct")
    rows = unique(
        source.logs(
            chain,
            [
                {"address": [vault], "topics": [[DEPOSIT], [], [who]]},
                {"address": [vault], "topics": [[WITHDRAW], [], [], [who]]},
                {"address": [vault], "topics": [[REDEEM_REQUEST], [], [who]]},
                {"address": [share, asset], "topics": [[TRANSFER_TOPIC0], [who]]},
                {"address": [share, asset], "topics": [[TRANSFER_TOPIC0], [], [who]]},
            ],
        )
    )
    declared_cash, declared_shares, actual_cash, actual_shares, requests = (
        Counter() for _ in range(5)
    )
    days, blocks, cash_legs = {}, {}, defaultdict(list)
    for row in rows:
        tx = row.transaction_hash
        if (
            not tx
            or not source.opening_pins[chain] < row.block_number <= source.closing_pins[chain]
        ):
            raise ValueError("Unpinned Centrifuge cash evidence")
        day = datetime.fromtimestamp(row.block_time, UTC).date()
        if not source.period.start <= day <= source.period.end:
            raise ValueError("Centrifuge cash outside reporting period")
        if tx in days and (days[tx] != day or blocks[tx] != row.block_number):
            raise ValueError("Inconsistent Centrifuge transaction identity")
        days[tx], blocks[tx] = day, row.block_number
        if row.address == vault and row.topic0 in (DEPOSIT, WITHDRAW):
            direction = 1 if row.topic0 == DEPOSIT else -1
            # Third-party funded/received collections need a separate basis
            # adapter; they must not be interpreted as the owner's cash.
            if (row.topic0 == DEPOSIT and (row.topic1 != who or row.topic2 != who)) or (
                row.topic0 == WITHDRAW and (row.topic2 != who or row.topic3 != who)
            ):
                raise ValueError("Centrifuge collection cash is not owned by the share holder")
            cash, shares = uint_words(row.data, 2)
            if cash == shares == 0:
                continue  # Protocol no-op claim; no cash or owned shares moved.
            if cash <= 0 or shares <= 0:
                raise ValueError("Centrifuge collection must have positive gross cash and shares")
            declared_cash[tx, direction] += cash
            declared_shares[tx, direction] += shares
        elif row.address == vault and row.topic0 == REDEEM_REQUEST:
            sender, shares = uint_words(row.data, 2)
            if row.topic1 != who or row.topic2 != who or not 0 < sender < 2**160 or shares <= 0:
                raise ValueError("Centrifuge redemption request has no owned controller/shares")
            requests[tx, -1] += shares
        elif row.address in (share, asset) and row.topic0 == TRANSFER_TOPIC0:
            if row.topic1 != who and row.topic2 != who:
                raise ValueError("Unowned Centrifuge transfer evidence")
            if row.topic1 == row.topic2:
                continue
            raw = uint_words(row.data, 1)[0]
            if not raw:
                continue
            # Capital is positive on cash payment/share acquisition.
            direction = (1 if row.topic2 == who else -1) * (1 if row.address == share else -1)
            (actual_shares if row.address == share else actual_cash)[tx, direction] += raw
            if row.address == asset:
                cash_legs[tx, direction].append(row)
        else:
            raise ValueError("Unexpected Centrifuge evidence")
    # Other ALM cash movements are outside this venue; include only proven
    # collection transactions. Share movements, however, need full coverage.
    matched_cash = {}
    for key, amount in declared_cash.items():
        candidates = cash_legs[key]
        exact = [r for r in candidates if uint_words(r.data, 1)[0] == amount]
        if len(exact) == 1:
            matched_cash[key] = exact
        elif not exact and actual_cash[key] == amount:
            matched_cash[key] = candidates
        else:
            # ALM batches may redeem this vault, collect another venue and
            # redeploy cash in one tx. Do not net those legs or guess a subset.
            raise ValueError("Centrifuge event cash has no unambiguous underlying transfer match")
    from .centrifuge_migrations import collect as custody_migrations

    migrated, migration_proof = custody_migrations(
        source, venue, rows, actual_shares, actual_cash, requests, config
    )
    for key, quantity in actual_shares.items():
        if key in requests:
            if quantity != requests[key]:
                raise ValueError("Centrifuge custody transfer differs from requested shares")
        elif key not in declared_shares and key not in migrated:
            raise ValueError("Centrifuge owned share transfers lack matching collection events")
    if any(actual_shares[key] != quantity for key, quantity in requests.items()):
        raise ValueError("Centrifuge redemption request lacks its owned share transfer")
    lo, hi = source.opening_pins[chain], source.closing_pins[chain]
    opening = position_source.balance_at(chain, venue.token.address.value, owner.value, lo)
    closing = position_source.balance_at(chain, venue.token.address.value, owner.value, hi)
    delta = sum(n * direction for (_, direction), n in actual_shares.items())
    if closing - opening != delta:
        raise ValueError("Centrifuge share transfers do not reconcile owned balances")
    daily = defaultdict(lambda: [Decimal(0), Decimal(0), 0])
    scale = Decimal(10**venue.underlying.decimals)
    stable_price = par_stable_price(venue.underlying)
    for (tx, direction), cash in declared_cash.items():
        amount = Decimal(cash) / scale * stable_price
        values = daily[days[tx]]
        values[0] += amount * direction
        if direction == -1:
            values[1] += amount
        values[2] += actual_shares[tx, direction] * direction
    flow = pd.DataFrame(
        [
            dict(
                block_date=day, daily_inflow=v[0], daily_assets_out=v[1], daily_net_shares_raw=v[2]
            )
            for day, v in sorted(daily.items())
        ],
        columns=["block_date", "daily_inflow", "daily_assets_out", "daily_net_shares_raw"],
    )
    flow["cum_inflow"] = flow["daily_inflow"].cumsum()
    flow["cum_net_shares_raw"] = flow["daily_net_shares_raw"].cumsum()
    proof = dict(
        custody_migrations=migration_proof,
        events_hash=digest(canonical(rows)),
        opening_shares_raw=str(opening),
        closing_shares_raw=str(closing),
        share_delta_raw=str(delta),
        collections=[
            dict(
                transaction=tx,
                date=str(days[tx]),
                direction=direction,
                cash_raw=str(cash),
                cash_transfer_log_indices=[r.log_index for r in matched_cash[tx, direction]],
                declared_shares_raw=str(declared_shares[tx, direction]),
                collection_tx_share_movement_raw=str(actual_shares[tx, direction]),
            )
            for (tx, direction), cash in sorted(declared_cash.items())
        ],
        share_movements=[
            dict(
                transaction=tx,
                date=str(days[tx]),
                direction=direction,
                transferred_shares_raw=str(quantity),
                requested_shares_raw=str(requests[tx, direction])
                if (tx, direction) in requests
                else None,
            )
            for (tx, direction), quantity in sorted(actual_shares.items())
        ],
    )
    return flow, proof
