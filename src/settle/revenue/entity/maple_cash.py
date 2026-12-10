"""Verified Maple queue proceeds for entity cash-flow investing activities."""

from collections import defaultdict
from datetime import date

from ...domain.config import load_prime_by_id
from ...domain.period import Period
from ...normalize.async_capital import capital_events
from ...normalize.prices import get_unit_price
from ...normalize.registry import get_block_resolver
from ..verification import canonical, digest


def collect(evidence, config):
    if config.get("maple_queue_proceeds") != "gross-investing":
        return None
    payment_proofs, failures = [], {}
    prime = load_prime_by_id(config["prime"])
    end = date.fromisoformat(evidence["cutoff"])
    for venue in prime.venues:
        if (
            venue.underlying is None
            or not venue.async_allocation
            or venue.async_allocation.kind != "maple"
        ):
            continue
        chain = str(venue.chain)
        owner = (venue.holder_override or prime.alm[venue.chain]).hex
        token, underlying = venue.token.address.hex, venue.underlying.address.hex
        source = evidence["chains"].get(chain, {})
        if not any(
            r["address"] == underlying
            and r["topic1"][-40:] == token[2:]
            and r["topic2"][-40:] == owner[2:]
            and int(r["data"], 16)
            for r in source.get("events", [])
        ):
            continue
        try:
            pins = source["pins"]
            period = Period(end.replace(day=1), end, {venue.chain: pins["closing"]["block"]})
            facts = capital_events(
                prime,
                venue,
                period,
                opening_block=pins["opening"]["block"],
                block_resolver=get_block_resolver("hypersync"),
                nav_at_block=lambda block, venue=venue: get_unit_price(venue, block),
            )
        except Exception as exc:
            failures[f"{chain}:{venue.id}:maple-queue"] = type(exc).__name__
            continue
        payment_proofs.extend(
            canonical(dict(fact, venue=venue.id, chain=chain, asset=underlying))
            for fact in facts
            if int(fact["cash_paid_raw"]) > 0
        )
    report = dict(
        cutoff=evidence["cutoff"],
        configuration_revision=config["revision"],
        payments=payment_proofs,
        failures=failures,
    )
    return dict(report, evidence_hash=digest(report))


def classify(events, evidence, config):
    """Match complete gross cash legs to the queue's owner-specific payment proof.

    The Obex statement treats gross redemption cash as investing proceeds.
    Allocation income is measured separately and reversed in operating cash.
    """
    if config.get("maple_queue_proceeds") != "gross-investing":
        return {}
    report = evidence.get("maple_queue")
    if report is None:
        return {}
    if (
        report["cutoff"] != evidence["cutoff"]
        or report["configuration_revision"] != config["revision"]
        or report["evidence_hash"]
        != digest({k: v for k, v in report.items() if k != "evidence_hash"})
    ):
        raise ValueError("Maple queue payment evidence differs")
    receipts = defaultdict(list)
    for event in events:
        receipts[
            event["chain"],
            event["block"],
            event["tx_hash"],
            event["from"],
            event["to"],
            event["token"],
        ].append(event)
    raw = {
        (chain, f"{r['tx_hash']}:{r['log_index']}"): int(r["data"], 16)
        for chain, source in evidence["chains"].items()
        for r in source.get("events", [])
    }
    for fact in report["payments"]:
        chain = fact["chain"]
        rows = receipts.get(
            (
                chain,
                fact["block"],
                fact["transaction_hash"],
                fact["token"],
                fact["owner"],
                fact["asset"],
            ),
            [],
        )
        if not rows or any(
            row["line_id"] != "unclassified" or row["id"] != row["source_event_id"] for row in rows
        ):
            continue
        ids = [row["source_event_id"].split(":", 1)[1] for row in rows]
        if not set(ids) <= set(fact["source_identities"]) or sum(
            raw.get((chain, identity), 0) for identity in ids
        ) != int(fact["cash_paid_raw"]):
            continue
        for row in rows:
            row.update(
                line_id="allocation-changes",
                reason="Verified Maple queue redemption cash proceeds",
                classification_evidence={
                    "venue": fact["venue"],
                    "queue_events": fact["request_payment_identities"],
                    "history_digest": digest(fact),
                },
            )
    return report["failures"]
