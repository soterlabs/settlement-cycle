#!/usr/bin/env python3
"""Price Spark's Savings-dependent allocations on their Sky-funded principal.

Readiness flags a position whose principal may include Savings deposits
(``savings_split_pending``) but does not split it. This step replays the
Savings-patched capital history once, with per-account funding attribution.
Savings draws, repayments and interest follow the provisional proportional
policy (docs/spark/savings-principal-policy-2026-10-09.md). Each such row is
then priced on its Sky-funded principal only, with readiness's own daily
rates, idle and SDE deductions and excess-credit rule. This is the method
used for September (#265), adopted as Spark's standing monthly method on
2026-12-16 (D1). Rows whose funding is uncertain on some days are still
priced, and those days are listed (D2). See
docs/spark/monthly-proportional-cost-scope-2026-12-16.md.

The output is the readiness document with those rows priced, so yields,
preview and the independent check run unchanged on it.
"""

import argparse
import gzip
import hashlib
import json
import logging
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from audit_spark_mixed_funding_yields import load_snapshot, save_snapshot, selected_accounts
from report_allocation_capital_readiness import (
    daily_rates,
    prepare_capital_history,
    price_daily,
    pricing_blocked,
)

from settle.compute.allocation_capital import replay_history
from settle.domain.config import load_prime_by_id
from settle.normalize.allocation_history_cache import load_history

ZERO = D(0)
METHOD = "proportional_sky_savings"
POLICY = (
    "Operator-confirmed Sky funding except Spark Savings. Savings-dependent allocations are "
    "priced on their Sky-funded principal only (proportional Sky/Savings funding)."
)
LIMITATIONS = [
    "Savings-funded principal follows the provisional proportional principal/interest policy; "
    "Savings (VSR) financing is not a venue cost.",
    "Funding marked uncertain on some days is still priced; those days are listed per allocation.",
]
REPLAY_SOURCES = [
    "src/settle/compute/allocation_capital.py",
    "src/settle/normalize/allocation_capital.py",
    "src/settle/normalize/allocation_history_cache.py",
    "scripts/price_spark_savings_split.py",
]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def split(capital, history, replay, control, idle):
    """The readiness result with every ``savings_split_pending`` row priced."""
    start, end = date.fromisoformat(capital["start"]), date.fromisoformat(capital["end"])
    if capital["prime"] != "spark" or control["prime_id"] != "spark" or (
        control["period"]["start"], control["period"]["end"]) != (capital["start"], capital["end"]):
        raise ValueError("Spark capital, funding and revenue periods must match")
    rates = daily_rates(control, start, end)
    days = sorted(rates)
    revenues = {r["venue_id"]: r for r in control["venue_breakdown"]}
    sde = {r["venue_id"]: {x["block_date"]: x["cum_value"] for x in r["daily"]}
           for r in control.get("sde_daily_breakdown", [])}
    config = {v.id: v for v in load_prime_by_id("spark").venues}
    pending = [r["venue"] for r in capital["allocations"] if r["status"] == "savings_split_pending"]
    accounts = selected_accounts(history, pending)
    rows = []
    for row in capital["allocations"]:
        if row["status"] != "savings_split_pending":
            rows.append(row)
            continue
        vid = row["venue"]
        sky, savings, uncertain = {}, {}, []
        for d in days:
            parts = [replay.daily_funding[date.fromisoformat(d)][a] for a in accounts[vid]]
            sky[d] = sum((p["sky_principal"] for p in parts), ZERO)
            savings[d] = sum((v for p in parts for v in p["savings_by_source"].values()), ZERO)
            if any(not x.is_finite() or x < 0 for x in (sky[d], savings[d])):
                raise ValueError(f"Invalid funding split for {vid} on {d}")
            if any(p["uncertain"] for p in parts):
                uncertain.append(d)
        revenue = revenues.get(vid)
        idle_days, sde_days = idle["daily"].get(vid, {}), sde.get(vid, {})
        row = dict(row,
                   borrowing_cost_method=METHOD,
                   average_sky_funded_principal=str(sum(sky.values(), ZERO) / len(days)),
                   average_savings_funded_principal=str(sum(savings.values(), ZERO) / len(days)),
                   funding_uncertain_days=uncertain)
        if pricing_blocked("spark", vid, config.get(vid), revenue, idle_days, sde_days, days, end):
            row["status"] = "deduction_or_revenue_metadata_pending"
        else:
            cost = price_daily(sky, rates, idle_days, sde_days)
            uncapped = price_daily(sky, rates, idle_days, sde_days, cap_deductions=False)
            row.update(status="calculable_under_assumption", cost_of_funds=str(cost),
                       excess_deduction_credit=str(cost - uncapped),
                       net_pnl=str(D(revenue["revenue"]) - cost) if revenue is not None else None)
        rows.append(row)
    return dict(capital, policy=POLICY, limitations=[*capital["limitations"], *LIMITATIONS],
                allocations=rows)


def replay_funding(history, start, end, snapshot, history_sha256):
    """Resume from a saved snapshot for these exact inputs, or replay and save one."""
    accounts = set(history.venue_accounts.values()) | {
        a for values in history.custody_accounts.values() for a in values}
    identity = {"schema": 3, "anchorage_return_policy": "all-principal", "history_sha256": history_sha256,
                "start": str(start), "end": str(end), "accounts": sorted(accounts),
                "replay_source_sha256": {p: sha256(p) for p in REPLAY_SOURCES}}
    try:
        replay = load_snapshot(snapshot, identity)
    except (ValueError, KeyError, OSError):
        logging.info("funding snapshot %s is stale or unreadable; replaying", snapshot)
        replay = None
    if replay is None:
        replay = replay_history(history, start, end, funding_accounts=accounts)
        save_snapshot(snapshot, identity, replay)
    return replay


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("readiness", "history", "control", "idle", "snapshot", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    inputs = [a.readiness, a.history, a.control, a.idle]
    if {a.output.resolve(), a.snapshot.resolve()} & {i.resolve() for i in inputs} or a.output == a.snapshot:
        p.error("Outputs must be distinct from each other and inputs")
    ready = json.loads(gzip.decompress(a.readiness.read_bytes()))
    if [r["prime"] for r in ready["results"]] != ["spark"]:
        p.error("Readiness must hold exactly Spark")
    # Bind to the exact history and control readiness priced.
    for path in (a.history, a.control):
        if ready["input_sha256"].get(str(path)) != sha256(path):
            p.error(f"{path} is not the input readiness used")
    idle = json.loads(a.idle.read_text())
    if idle["control_sha256"] != sha256(a.control):
        p.error("Idle deductions belong to a different control")
    capital = ready["results"][0]
    with gzip.open(a.history, "rt") as f:
        key = json.loads(next(f))["fingerprint"]
    history = load_history(a.history, key)
    if history is None:
        p.error("Invalid normalized history")
    history = prepare_capital_history("spark", history, apply_capital_adapters=True)
    logging.basicConfig(level=logging.INFO)
    start, end = date.fromisoformat(capital["start"]), date.fromisoformat(capital["end"])
    replay = replay_funding(history, start, end, a.snapshot, sha256(a.history))
    result = split(capital, history, replay, json.loads(a.control.read_text()), idle)
    out = dict(ready, results=[result])
    out["savings_split"] = {"method": METHOD, "readiness_sha256": sha256(a.readiness),
                            "funding_snapshot_sha256": sha256(a.snapshot),
                            "idle_sha256": sha256(a.idle)}
    out["source_sha256"] = {**ready["source_sha256"],
                            **{p: sha256(p) for p in [*REPLAY_SOURCES,
                                                      "scripts/audit_spark_mixed_funding_yields.py"]}}
    a.output.write_bytes(gzip.compress((json.dumps(out, indent=2) + "\n").encode(), mtime=0))
    counts = {}
    for r in result["allocations"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(json.dumps({"statuses": counts}), flush=True)


if __name__ == "__main__":
    main()
