"""Recognize owned underlying cash released by indexed lending pools."""

from collections import defaultdict

from ...domain.config import load_prime_by_id
from ...normalize.async_capital import receipt, topic
from ...normalize.async_protocols import address_view
from ..spark_onchain import topic as address_topic
from ..verification import digest

WITHDRAW = topic("Withdraw(address,address,address,uint256)")


def collect(evidence, config):
    """Prove the gross payout using the reserve token's pool at the event block."""
    venue_ids = set(config.get("indexed_lending_withdrawals", []))
    if not venue_ids:
        return None
    prime = load_prime_by_id(config["prime"])
    proven, failures = {}, {}
    for venue in prime.venues:
        if venue.id not in venue_ids or str(venue.pricing_category) != "C" or not venue.underlying:
            continue
        chain = str(venue.chain)
        owner = venue.holder_override or prime.alm[venue.chain]
        token, underlying = venue.token.address, venue.underlying.address
        groups = defaultdict(list)
        for event in evidence["chains"].get(chain, {}).get("events", []):
            if (
                event["address"] == underlying.hex
                and event["topic1"] == address_topic(token.hex)
                and event["topic2"] == address_topic(owner.hex)
                and int(event["data"], 16) > 0
            ):
                groups[event["block"], event["tx_hash"]].append(event)
        for (block, tx), events in groups.items():
            try:
                if (
                    address_view(venue.chain, token, "UNDERLYING_ASSET_ADDRESS()", block)
                    != underlying
                ):
                    raise ValueError("Underlying does not match the configured reserve")
                pool = address_view(venue.chain, token, "POOL()", block).hex
                transaction = receipt(venue.chain, tx)
                if int(transaction["blockNumber"], 16) != block:
                    raise ValueError("Withdrawal receipt has a different block")
                topics = [
                    WITHDRAW,
                    address_topic(underlying.hex),
                    address_topic(owner.hex),
                    address_topic(owner.hex),
                ]
                withdrawals = [
                    log
                    for log in transaction["logs"]
                    if log["address"].lower() == pool
                    and log["topics"] == topics
                    and not log.get("removed")
                    and len(log["data"]) == 66
                ]
                by_index = {int(log["logIndex"], 16): log for log in transaction["logs"]}
                if any(
                    not (log := by_index.get(event["log_index"]))
                    or log["address"].lower() != underlying.hex
                    or log.get("removed")
                    or log["topics"] != [event["topic0"], event["topic1"], event["topic2"]]
                    or log["data"] != event["data"]
                    for event in events
                ):
                    raise ValueError("Cash transfer does not match the transaction receipt")
                if sum(int(log["data"], 16) for log in withdrawals) != sum(
                    int(event["data"], 16) for event in events
                ):
                    raise ValueError("Pool withdrawals do not explain the complete cash payout")
            except Exception as exc:
                failures[f"{chain}:{venue.id}:{tx}"] = type(exc).__name__
                continue
            for event in events:
                identity = f"{chain}:{tx}:{event['log_index']}"
                proven[identity] = dict(
                    venue=venue.id,
                    pool=pool,
                    event_hash=digest(event),
                    withdrawal_log_indices=[int(log["logIndex"], 16) for log in withdrawals],
                )
    report = dict(
        cutoff=evidence["cutoff"],
        configuration_revision=config["revision"],
        proven=proven,
        failures=failures,
    )
    return dict(report, evidence_hash=digest(report))


def classify(events, evidence, config):
    report = evidence.get("indexed_lending_cash")
    if not config.get("indexed_lending_withdrawals") or report is None:
        return {}
    if (
        report["cutoff"] != evidence["cutoff"]
        or report["configuration_revision"] != config["revision"]
        or report["evidence_hash"]
        != digest({k: v for k, v in report.items() if k != "evidence_hash"})
    ):
        raise ValueError("Indexed lending cash evidence differs")
    raw_hashes = {
        f"{chain}:{event['tx_hash']}:{event['log_index']}": digest(event)
        for chain, source in evidence["chains"].items()
        for event in source.get("events", [])
        if f"{chain}:{event['tx_hash']}:{event['log_index']}" in report["proven"]
    }
    for event in events:
        proof = report["proven"].get(event["id"])
        if proof and event["line_id"] == "unclassified":
            if raw_hashes.get(event["id"]) != proof["event_hash"]:
                raise ValueError("Pool payout proof does not match the captured cash event")
            event.update(
                line_id="allocation-changes",
                reason="Verified lending pool withdrawal cash",
                classification_evidence=proof,
            )
    return report["failures"]
