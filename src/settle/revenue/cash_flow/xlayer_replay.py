"""Add a verified X Layer cash capture to a retained Spark month."""

import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from importlib.resources import files

from ..verification import digest
from .classify import cash_measurements, collect_ledger
from .evidence import validate_evidence
from .model import amount, metric, subtotals, total, validate

SAVINGS_LINES = {"deposits", "savings-interest-paid", "unclassified"}


def bridge_pairs():
    return json.loads(files(__package__).joinpath("spark-xlayer-cctp-2026.v1.json").read_text())


def classify_bridge_legs(entries, document):
    period = document["period_start"], document["cutoff"]
    by_id = {}

    def add(leg, sign, line, message=None, *, bridge="cctp"):
        day = datetime.fromtimestamp(leg["timestamp"], UTC).date().isoformat()
        if period[0] <= day <= period[1]:
            key = (leg["chain"], leg["tx_hash"], leg["log_index"])
            if key in by_id:
                raise ValueError("Duplicate reviewed bridge leg")
            by_id[key] = (leg, sign, line, message, bridge)

    proof = bridge_pairs()
    for pair in proof["pairs"]:
        source, destination = pair["source"], pair["destination"]
        if (
            {source["chain"], destination["chain"]} != {"xlayer", "ethereum"}
            or source["raw_usdc"] != destination["raw_usdc"]
            or source["timestamp"] > destination["timestamp"]
        ):
            raise ValueError("Invalid attested X Layer bridge pair")
        add(source, -1, "internal-routing", pair["nonce"])
        add(destination, 1, "internal-routing", pair["nonce"])
    for pair in proof.get("usdt0_pairs", []):
        source, destination = pair["source"], pair["destination"]
        if (
            source["chain"] != "ethereum" or destination["chain"] != "xlayer"
            or source["raw_usdc"] != destination["raw_usdc"]
            or source["timestamp"] > destination["timestamp"]
        ):
            raise ValueError("Invalid attested X Layer USDT0 bridge pair")
        add(source, -1, "internal-routing", pair["guid"], bridge="usdt0")
        add(destination, 1, "internal-routing", pair["guid"], bridge="usdt0")
    for leg in proof["allocations"]:
        add(leg, leg["sign"], "allocation-changes")

    routed, allocations = [], []
    for entry in entries:
        key = (entry["chain"], entry["tx_hash"], entry["log_index"])
        if key not in by_id:
            continue
        leg, sign, target, message, bridge = by_id.pop(key)
        expected = Decimal(leg["raw_usdc"]) / 10**6 * sign
        if (
            entry["line_id"] not in {"unclassified", "internal-routing", target}
            or any(entry[field] != leg[field] for field in ("token", "from", "to", "timestamp"))
            or Decimal(entry["amount_usd"]) != expected
        ):
            raise ValueError("Retained cash event differs from its reviewed bridge or vault leg")
        if entry["line_id"] == "unclassified":
            routed.append(expected)
        if target == "allocation-changes" and entry["line_id"] != target:
            allocations.append(expected)
        entry["line_id"] = target
        if message and bridge == "cctp":
            entry.update(
                reason="Paired Spark spUSDC CCTP transfer between Ethereum and X Layer",
                cctp_nonce=message,
            )
        elif message:
            entry.update(
                reason="Paired Spark USDT0 LayerZero transfer between Ethereum and X Layer",
                layerzero_guid=message,
            )
        elif leg["chain"] == "xlayer":
            entry.update(
                reason="Verified Spark Blue Chip USDC vault subscription or redemption on X Layer",
                vault_event_id=f"xlayer:{leg['tx_hash']}:{leg['vault_log_index']}",
            )
        else:
            entry["reason"] = "Ethereum spUSDC share mint or burn paired to the CCTP cash movement"
    if by_id:
        raise ValueError(f"{len(by_id)} reviewed bridge or vault legs are missing from the cash capture")
    return routed, allocations


def replay(document, existing_events, source, config):
    if document["configuration_revision"] != config["revision"]:
        raise ValueError("X Layer replay configuration differs")
    if document["balance_witnesses"]["xlayer"]["pins"]:
        return document, existing_events
    if source["chain"] != "xlayer" or source["status"] != "available":
        raise ValueError("Incomplete X Layer cash capture")
    chains = {
        key: {"chain": key, "status": "unavailable"} for key in config["wallets"]
    }
    chains["xlayer"] = source
    evidence = dict(
        cutoff=document["cutoff"], configuration_revision=config["revision"], chains=chains
    )
    validate_evidence(evidence, config)
    ledger = collect_ledger(evidence, config=config)
    if ledger["savings"]["failures"]:
        raise ValueError("Incomplete X Layer savings principal history")
    new_events = ledger["entries"]
    if any(
        entry["line_id"] not in SAVINGS_LINES | {"internal-routing"} for entry in new_events
    ):
        raise ValueError("X Layer event requires separate allocation or receipt review")
    if any(e["chain"] == "xlayer" for e in existing_events):
        raise ValueError("Retained cash ledger already contains X Layer events")
    events = deepcopy([*existing_events, *new_events])
    original_unclassified = sum(e["line_id"] == "unclassified" for e in new_events)
    routed, allocations = classify_bridge_legs(events, document)
    candidate = deepcopy(document)
    witnesses = candidate["balance_witnesses"]
    witnesses["xlayer"] = {"pins": source["pins"], "balances": source["balances"]}
    metrics = candidate["metrics"]
    for line in sorted(SAVINGS_LINES | {"allocation-changes"}):
        entries = [e for e in new_events if e["line_id"] == line]
        is_unclassified = line == "unclassified"
        is_allocation = line == "allocation-changes"
        if not entries and not (is_unclassified and routed) and not (is_allocation and allocations):
            continue
        key = "unclassified-net" if is_unclassified else line
        prior = metrics[key]
        delta = sum((Decimal(e["amount_usd"]) for e in entries), Decimal(0))
        if is_unclassified:
            delta -= sum(routed, Decimal(0))
        if is_allocation:
            delta += sum(allocations, Decimal(0))
        revised = metric(
            (amount(prior) or Decimal(0)) + delta,
            complete=prior["status"] == "available" and line != "unclassified",
            reason=prior["reason"],
            quality=prior["quality"],
            refs=[*prior["source_paths"], "xlayer-cash-capture:" + digest(source)],
        )
        if "event_count" in prior:
            revised["event_count"] = prior["event_count"] + len(entries) - (
                len(routed) if is_unclassified else 0
            ) + (len(allocations) if is_allocation else 0)
        if "estimate_components" in prior:
            revised["estimate_components"] = prior["estimate_components"]
        metrics[key] = revised
    subtotals(metrics)
    metrics.update(cash_measurements(witnesses, config))
    if proof := candidate.get("cash_perimeter"):
        from .cash_perimeter import metrics_with_perimeter

        metrics.update(metrics_with_perimeter(metrics, candidate, proof))
    metrics["reconciliation-gap"] = total([
        ("measured-change", 1, metrics["measured-change"]),
        ("net-cash-change", -1, metrics["net-cash-change"]),
    ])
    summary = next(row for row in candidate["event_summaries"] if row["chain"] == "xlayer")
    summary.update(
        events=len(source["events"]), status=source["status"], pins=source["pins"],
        balance_count=len(source["balances"]),
    )
    coverage = candidate["coverage"]
    coverage["missing_chains"] = [c for c in coverage["missing_chains"] if c != "xlayer"]
    coverage["unclassified_events"] += original_unclassified - len(routed)
    candidate.update(
        event_digest=digest(candidate["event_summaries"]),
        cash_event_digest=digest(events),
        cash_event_count=len(events),
    )
    return validate(candidate), events
