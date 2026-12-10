"""Reviewed same-day share sales at actual independently observed consideration.

A cash payment can precede delivery in another transaction. Only explicit event
links authorize matching; there is no nearest-payment guess or target amount.
Cross-period settlement and unmatched transfers need a separate claim ledger.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pandas as pd

from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.sources.hypersync_venue_events import uint_words
from ..spark_onchain import topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest


def correct(source, venue, flows, resolver, price_at_block, config):
    rules = config.get("matched_share_sales", {}).get(venue.id, [])
    active = [
        r
        for r in rules
        if source.period.start <= date.fromisoformat(r["date"]) <= source.period.end
    ]
    if not active:
        return flows, None
    chain, token = str(venue.chain), venue.token.address.hex
    owner = venue.holder_override or source.prime.alm[venue.chain]
    approved = {a.hex for a in venue.share_burn_destinations or []}
    if str(venue.pricing_category) != "B":
        raise ValueError("Matched share sale requires a registered vault")
    daily = defaultdict(Decimal)
    for row in flows.to_dict("records"):
        daily[row["block_date"]] += Decimal(str(row["daily_inflow"]))
    seen, proof = set(), []
    for rule in active:
        cash_meta = config["tokens"].get(chain, {}).get(rule["cash_token"], {})
        if (
            rule["chain"] != chain
            or rule["share_token"] != token
            or rule["owner"] != owner.hex
            or rule["counterparty"] not in approved
            or rule["counterparty"] == owner.hex
            or not rule.get("source")
            or cash_meta.get("cash") is not True
            or cash_meta.get("symbol") not in {"USDS", "USDC", "USDT", "DAI"}
            or rule["share_tx"] == rule["cash_tx"]
        ):
            raise ValueError(
                "Share-sale link does not identify an approved owner/counterparty/cash token"
            )
        who, peer = topic(owner.hex), topic(rule["counterparty"])
        rows = unique(
            source.logs(
                chain,
                [
                    dict(address=[token], topics=[[TRANSFER_TOPIC0], [who], [peer]]),
                    dict(address=[rule["cash_token"]], topics=[[TRANSFER_TOPIC0], [peer], [who]]),
                ],
            )
        )
        shares = [r for r in rows if r.address == token and r.transaction_hash == rule["share_tx"]]
        cash = [
            r
            for r in rows
            if r.address == rule["cash_token"] and r.transaction_hash == rule["cash_tx"]
        ]
        if len(shares) != 1 or len(cash) != 1:
            raise ValueError(
                "Share-sale link requires unique independently captured cash and share legs"
            )
        share, paid = shares[0], cash[0]
        for r, sender, receiver in [(share, who, peer), (paid, peer, who)]:
            identity = (chain, r.transaction_hash, r.log_index)
            if (
                identity in seen
                or r.topic0 != TRANSFER_TOPIC0
                or r.topic1 != sender
                or r.topic2 != receiver
                or not source.opening_pins[chain] < r.block_number <= source.closing_pins[chain]
                or str(datetime.fromtimestamp(r.block_time, UTC).date()) != rule["date"]
                or uint_words(r.data, 1)[0] <= 0
            ):
                raise ValueError("Share-sale leg has invalid owner/date/pin or is reused")
            seen.add(identity)
        if (
            source.number(chain, rule["cash_token"], "decimals()", paid.block_number)
            != cash_meta["decimals"]
        ):
            raise ValueError("Share-sale cash decimals differ from chain")
        day = date.fromisoformat(rule["date"])
        block = resolver.block_at_or_before(chain, datetime.combine(day, time.max, UTC))
        old = (
            -Decimal(uint_words(share.data, 1)[0])
            / 10**venue.token.decimals
            * price_at_block(block)
        )
        actual = Decimal(uint_words(paid.data, 1)[0]) / 10 ** cash_meta["decimals"]
        daily[day] += -actual - old
        proof.append(
            dict(
                rule=rule,
                share=canonical(share),
                cash=canonical(paid),
                actual_cash=str(actual),
                replaced_eod_capital=str(old),
            )
        )
    out = pd.DataFrame(
        [dict(block_date=d, daily_inflow=v) for d, v in sorted(daily.items())],
        columns=["block_date", "daily_inflow"],
    )
    out["cum_inflow"] = out["daily_inflow"].cumsum()
    return out, dict(links=proof, evidence_hash=digest(proof))


def classifications(native):
    result = {}
    for fact in (native or {}).get("positions", {}).values():
        proof = fact.get("evidence", {}).get("reconstruction", {}).get("share_sale_cash")
        if proof is None:
            continue
        if proof.get("evidence_hash") != digest(proof["links"]):
            raise ValueError("Share-sale evidence hash differs")
        for link in proof["links"]:
            row, rule = link["cash"], link["rule"]
            key = f"{rule['chain']}:{row['transaction_hash']}:{row['log_index']}"
            if key in result:
                raise ValueError("Share-sale cash cannot be classified twice")
            result[key] = dict(token=row["address"], amount=Decimal(link["actual_cash"]))
    return result
