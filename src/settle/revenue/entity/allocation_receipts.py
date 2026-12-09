"""Provisional identified-source receipts in a token that remains an allocation.

Remove the exact observed receipt from raw-token capital, so closing less
opening less capital recognizes it once. These receipts are not ALM cash and
do not establish an accrued receivable or an issuer earning-rate forecast.
"""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.sources.hypersync_venue_events import uint_words
from ..spark_onchain import topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest


def correct(source, venue, flows, config):
    rules = config.get("allocation_receipt_sources", {}).get(venue.id, [])
    if not rules:
        return flows, None
    chain = str(venue.chain)
    owner = venue.holder_override or source.prime.alm[venue.chain]
    token = venue.token.address.hex
    if str(venue.pricing_category) != "A" or venue.external_yield_source:
        raise ValueError(
            "Receipt exclusion requires a raw allocation with no other yield classifier"
        )
    token_spec = config["tokens"].get(chain, {}).get(token, {})
    if token_spec.get("cash") is not False or token_spec.get("decimals") != venue.token.decimals:
        raise ValueError("Issuer receipt must be registered as a non-cash allocation")
    if (
        source.number(chain, token, "decimals()", source.closing_pins[chain])
        != venue.token.decimals
    ):
        raise ValueError("Issuer reward token decimals differ from chain")
    payers = set()
    for rule in rules:
        if (
            rule["chain"] != chain
            or rule["token"] != token
            or rule["owner"] != owner.hex
            or not rule.get("source")
            or rule["payer"] in payers
            or rule["payer"] in config["wallets"][chain]
            or rule.get("classification") != "unmatched_allocation_token_receipt"
            or rule.get("quality") != "estimate"
        ):
            raise ValueError("Issuer reward source scope/identity differs")
        payers.add(rule["payer"])
    rows = unique(
        source.logs(
            chain,
            [
                dict(
                    address=[token],
                    topics=[
                        [TRANSFER_TOPIC0],
                        [topic(p) for p in sorted(payers)],
                        [topic(owner.hex)],
                    ],
                )
            ],
        )
    )
    receipts = defaultdict(Decimal)
    for row in rows:
        day = datetime.fromtimestamp(row.block_time, UTC).date()
        if (
            not row.transaction_hash
            or not source.opening_pins[chain] < row.block_number <= source.closing_pins[chain]
            or not source.period.start <= day <= source.period.end
            or row.address != token
            or row.topic0 != TRANSFER_TOPIC0
            or row.topic1 not in {topic(p) for p in payers}
            or row.topic2 != topic(owner.hex)
        ):
            raise ValueError("Issuer reward receipt is outside the pinned owner/source scope")
        receipts[day] += Decimal(uint_words(row.data, 1)[0]) / 10**venue.token.decimals
    daily = defaultdict(Decimal)
    for row in flows.to_dict("records"):
        daily[row["block_date"]] += Decimal(str(row["daily_inflow"]))
    for day, value in receipts.items():
        daily[day] -= value
    result = pd.DataFrame(
        [dict(block_date=day, daily_inflow=value) for day, value in sorted(daily.items())],
        columns=["block_date", "daily_inflow"],
    )
    result["cum_inflow"] = result["daily_inflow"].cumsum()
    return result, dict(
        basis="provisional_unmatched_allocation_token_receipts_removed_from_capital_once",
        quality="estimate",
        sources=rules,
        receipts=canonical(rows),
        amount=str(sum(receipts.values(), Decimal(0))),
        events_hash=digest(canonical(rows)),
    )
