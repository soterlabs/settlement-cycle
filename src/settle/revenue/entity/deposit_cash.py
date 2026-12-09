"""Replace daily-NAV deposit estimates with proved actual underlying capital.

Withdrawal-queue corrections retain their existing share/NAV convention. Only
direct deposits are corrected here, before the existing async custody bridge.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime, time
from decimal import Decimal

import pandas as pd

from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.prices import par_stable_price
from ...normalize.sources.hypersync_venue_events import DEPOSIT, uint_words
from ..spark_onchain import topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest


def correct(source, venue, flows, resolver, price_at_block):
    chain = str(venue.chain)
    owner = venue.holder_override or source.prime.alm[venue.chain]
    who, zero = topic(owner.hex), "0x" + "0" * 64
    vault, asset = venue.token.address.hex, venue.underlying.address.hex
    rows = unique(
        source.logs(
            chain,
            [
                {"address": [vault], "topics": [[DEPOSIT], [], [who]]},
                {"address": [vault], "topics": [[TRANSFER_TOPIC0], [zero], [who]]},
                {"address": [asset], "topics": [[TRANSFER_TOPIC0], [who], [topic(vault)]]},
            ],
        )
    )
    deposits, minted, assets, paid = (Counter() for _ in range(4))
    days = {}
    for r in rows:
        tx = r.transaction_hash
        if not tx or not source.opening_pins[chain] < r.block_number <= source.closing_pins[chain]:
            raise ValueError("Unpinned deposit capital evidence")
        day = datetime.fromtimestamp(r.block_time, UTC).date()
        if not source.period.start <= day <= source.period.end:
            raise ValueError("Deposit capital outside reporting period")
        if tx in days and days[tx] != day:
            raise ValueError("Inconsistent deposit transaction time")
        days[tx] = day
        if r.address == vault and r.topic0 == DEPOSIT and r.topic2 == who:
            cash, shares = uint_words(r.data, 2)
            deposits[tx] += shares
            assets[tx] += cash
        elif (
            r.address == vault
            and r.topic0 == TRANSFER_TOPIC0
            and r.topic1 == zero
            and r.topic2 == who
        ):
            minted[tx] += uint_words(r.data, 1)[0]
        elif (
            r.address == asset
            and r.topic0 == TRANSFER_TOPIC0
            and r.topic1 == who
            and r.topic2 == topic(vault)
        ):
            paid[tx] += uint_words(r.data, 1)[0]
        else:
            raise ValueError("Unexpected deposit capital evidence")
    if deposits != minted or assets != paid:
        raise ValueError("Deposits must match gross owned share mints and actual capital paid")
    daily = defaultdict(Decimal)
    for r in flows.to_dict("records"):
        daily[r["block_date"]] += Decimal(str(r["daily_inflow"]))
    corrections = []
    for tx in sorted(deposits):
        day = days[tx]
        # Match the original share-flow helper's daily NAV clock exactly.
        block = resolver.block_at_or_before(chain, datetime.combine(day, time.max, UTC))
        old = Decimal(deposits[tx]) / 10**venue.token.decimals * price_at_block(block)
        cash = (
            Decimal(assets[tx]) / 10**venue.underlying.decimals * par_stable_price(venue.underlying)
        )
        daily[day] += cash - old
        corrections.append(
            dict(tx=tx, date=str(day), actual_cash=str(cash), replaced_share_nav=str(old))
        )
    out = pd.DataFrame(
        [dict(block_date=day, daily_inflow=amount) for day, amount in sorted(daily.items())],
        columns=["block_date", "daily_inflow"],
    )
    out["cum_inflow"] = out["daily_inflow"].cumsum()
    return out, dict(events_hash=digest(canonical(rows)), corrections=corrections)
