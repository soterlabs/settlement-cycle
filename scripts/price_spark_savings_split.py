#!/usr/bin/env python3
"""Price Spark's allocations on their Sky-funded principal (proportional Sky/Savings).

Readiness prices on original capital and only flags a position whose
principal may include Savings deposits (``savings_split_pending``). This step
replays the Savings-patched capital history once, with per-account funding
attribution. Savings draws, repayments and interest follow the provisional
proportional policy (docs/spark/savings-principal-policy-2026-10-09.md). It
then prices every allocation readiness could price, plus every Savings-
dependent one, on its Sky-funded principal only. It uses readiness's own
daily rates, idle and SDE deductions and excess-credit rule. This is the
September (#265) method, adopted as Spark's standing monthly method on
2026-12-16 (D1). Rows whose funding is uncertain on some days are still
priced, and those days are listed (D2). Original capital that is neither
Sky- nor Savings-funded in the replay (e.g. an unmatched receipt) is shown
per row as a capital gap, never silently priced. See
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

from audit_spark_mixed_funding_yields import load_snapshot, save_snapshot
from report_allocation_capital_readiness import (
    daily_rates,
    markdown,
    prepare_capital_history,
    price_daily,
    pricing_blocked,
    source_files,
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
PRICED = ("calculable_under_assumption", "savings_split_pending")
GAP = D("0.01")


def replay_sources():
    """Everything the replay and its pricing execute; a change invalidates the snapshot."""
    return sorted({str(p) for p in source_files(True)} | {
        "src/settle/normalize/allocation_capital.py", "src/settle/normalize/allocation_history_cache.py",
        "config/capital-tracing/spark-par-swap-gains.json", "scripts/price_spark_savings_split.py",
        "scripts/audit_spark_mixed_funding_yields.py"})


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def venue_accounts(history, venue):
    return ([history.venue_accounts[venue]] if venue in history.venue_accounts else []) + \
        history.custody_accounts.get(venue, [])


def unpriced(row, status, **extra):
    row = {k: v for k, v in row.items() if k != "excess_deduction_credit"}
    return dict(row, status=status, cost_of_funds=None, net_pnl=None, **extra)


def split(capital, history, replay, control, idle):
    """The readiness result with its priceable rows priced on Sky-funded principal."""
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
    candidates = {r["venue"]: venue_accounts(history, r["venue"])
                  for r in capital["allocations"] if r["status"] in PRICED}
    owners = {}
    for vid, accounts in candidates.items():
        for a in accounts:
            owners.setdefault(a, []).append(vid)
    shared = {v for vids in owners.values() if len(vids) > 1 for v in vids}
    rows = []
    for row in capital["allocations"]:
        vid = row["venue"]
        if vid not in candidates:
            rows.append(row)
            continue
        if vid in shared:
            # Its Sky principal cannot be split between the venues sharing it.
            others = sorted({o for a in candidates[vid] for o in owners[a]} - {vid})
            rows.append(unpriced(row, "capital_measurement_gap", borrowing_cost_method=None,
                                 measurement_issues=[*row.get("measurement_issues", []),
                                                     f"funding account shared with {', '.join(others)}"]))
            continue
        sky, savings, gap, uncertain = {}, {}, {}, []
        for d in days:
            parts = [replay.daily_funding[date.fromisoformat(d)][a] for a in candidates[vid]]
            sky[d] = sum((p["sky_principal"] for p in parts), ZERO)
            savings[d] = sum((v for p in parts for v in p["savings_by_source"].values()), ZERO)
            if any(not x.is_finite() or x < 0 for x in (sky[d], savings[d])):
                raise ValueError(f"Invalid funding split for {vid} on {d}")
            gap[d] = D(row["daily_principal"][d]) - sky[d] - savings[d]
            if any(p["uncertain"] for p in parts):
                uncertain.append(d)
        revenue = revenues.get(vid)
        idle_days, sde_days = idle["daily"].get(vid, {}), sde.get(vid, {})
        funding = dict(
            average_sky_funded_principal=str(sum(sky.values(), ZERO) / len(days)),
            average_savings_funded_principal=str(sum(savings.values(), ZERO) / len(days)),
            # Original capital the replay funds from neither Sky nor Savings
            # (e.g. an unmatched receipt), or negative when Sky refinanced more.
            average_capital_gap=str(sum(gap.values(), ZERO) / len(days)),
            capital_gap_days=[d for d in days if abs(gap[d]) > GAP],
            funding_uncertain_days=uncertain)
        if pricing_blocked("spark", vid, config.get(vid), revenue, idle_days, sde_days, days, end):
            rows.append(unpriced(row, "deduction_or_revenue_metadata_pending", borrowing_cost_method=None,
                                 **funding))
            continue
        cost = price_daily(sky, rates, idle_days, sde_days)
        uncapped = price_daily(sky, rates, idle_days, sde_days, cap_deductions=False)
        rows.append(dict(row, **funding, status="calculable_under_assumption", borrowing_cost_method=METHOD,
                         cost_of_funds=str(cost), excess_deduction_credit=str(cost - uncapped),
                         net_pnl=str(D(revenue["revenue"]) - cost) if revenue is not None else None))
    return dict(capital, policy=POLICY, limitations=[*capital["limitations"], *LIMITATIONS],
                allocations=rows)


def replay_funding(history, start, end, snapshot, history_sha256):
    """Resume from a saved snapshot for these exact inputs, or replay and save one."""
    accounts = set(history.venue_accounts.values()) | {
        a for values in history.custody_accounts.values() for a in values}
    identity = {"schema": 3, "anchorage_return_policy": "all-principal", "history_sha256": history_sha256,
                "start": str(start), "end": str(end), "accounts": sorted(accounts),
                "replay_source_sha256": {p: sha256(p) for p in replay_sources()}}
    try:
        replay = load_snapshot(snapshot, identity)
    except Exception:  # a cache: anything unreadable or stale is replayed
        logging.info("funding snapshot %s is stale or unreadable; replaying", snapshot)
        replay = None
    if replay is None:
        replay = replay_history(history, start, end, funding_accounts=accounts)
        save_snapshot(snapshot, identity, replay)
    return replay


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("readiness", "history", "control", "idle", "snapshot", "output", "markdown"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    inputs = [a.readiness, a.history, a.control, a.idle]
    outputs = [a.output, a.snapshot, a.markdown]
    if {o.resolve() for o in outputs} & {i.resolve() for i in inputs} or len({o.resolve() for o in outputs}) < 3:
        p.error("Outputs must be distinct from each other and inputs")
    ready = json.loads(gzip.decompress(a.readiness.read_bytes()))
    if [r["prime"] for r in ready["results"]] != ["spark"]:
        p.error("Readiness must hold exactly Spark")
    # Bind to the exact history and control readiness priced.
    for path in (a.history, a.control, a.idle):
        if ready["input_sha256"].get(str(path)) != sha256(path):
            p.error(f"{path} is not the input readiness used")
    idle = json.loads(a.idle.read_text())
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
    out["source_sha256"] = {**ready["source_sha256"], **{p: sha256(p) for p in replay_sources()}}
    a.output.write_bytes(gzip.compress((json.dumps(out, indent=2) + "\n").encode(), mtime=0))
    a.markdown.write_text(markdown([result]))
    counts = {}
    for r in result["allocations"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(json.dumps({"statuses": counts}), flush=True)


if __name__ == "__main__":
    main()
