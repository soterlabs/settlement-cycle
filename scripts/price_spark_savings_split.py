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
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from audit_spark_mixed_funding_yields import load_snapshot, save_snapshot, write_json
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
# D4 (2026-12-16): a single untraced outflow account whose month's cost-equivalent
# reaches this blocks publication for review (scripts/verify_allocation_preview.py).
UNTRACED_REVIEW_THRESHOLD = D(1_000_000)
TOLERANCE = D("0.000001")
GAP = D("0.01")


def replay_sources():
    """Everything the replay and its pricing execute; a change invalidates the snapshot."""
    root = Path.cwd().resolve()
    return sorted({str(Path(p).resolve().relative_to(root)) for p in source_files(True)} | {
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


def outside_path(snapshot):
    return snapshot.with_name(snapshot.name.removesuffix(".json.gz") + ".outside.json.gz")


def replay_funding(history, start, end, snapshot, history_sha256):
    """Resume from a saved snapshot for these exact inputs, or replay and save one.

    Returns the replay and, per day, the Sky-funded principal of every account
    outside the allocations (PSM, Savings interest, untraced outflows, bridges):
    the prime-level side of the reconciliation.
    """
    accounts = set(history.venue_accounts.values()) | {
        a for values in history.custody_accounts.values() for a in values}
    identity = {"schema": 3, "anchorage_return_policy": "all-principal", "history_sha256": history_sha256,
                "start": str(start), "end": str(end), "accounts": sorted(accounts),
                "replay_source_sha256": {p: sha256(p) for p in replay_sources()}}
    try:
        replay = load_snapshot(snapshot, identity)
        saved = json.loads(gzip.decompress(outside_path(snapshot).read_bytes())) if replay else None
        if saved is not None and saved["identity"] != identity:
            raise ValueError("stale outside-account snapshot")
        outside = saved and {d: {a: D(v) for a, v in rows.items()} for d, rows in saved["daily"].items()}
    except Exception:  # a cache: anything unreadable or stale is replayed
        logging.info("funding snapshot %s is stale or unreadable; replaying", snapshot)
        replay = outside = None
    if replay is None or outside is None:
        replay = replay_history(history, start, end, funding_accounts=accounts)
        outside = {str(day): {a: total for a, ilks in by_account.items()
                              if a not in accounts and (total := sum(ilks.values(), ZERO))}
                   for day, by_account in replay.daily_by_ilk.items() if start <= day <= end}
        write_json(outside_path(snapshot), {"identity": identity, "daily": outside}, compressed=True)
        save_snapshot(snapshot, identity, replay)
    return replay, outside


def reconcile(capital, history, replay, outside, control, idle):
    """Global Sky cost = venue costs + named prime-level lines.

    Check each charge independently against daily Sky principal less capped
    idle and Sky-direct deductions. Bridge the daily cost to settlement cost
    after the sUSDS reimbursement without assigning the rebate to venues.

    ``debt_outside_capital_history`` is Sky debt the capture does not hold:
    MSC payments and Vat-rate accrual, and any draw or repayment the capture
    missed. In September (#265) it was exactly MSC + Vat accrual.
    """
    start, end = date.fromisoformat(capital["start"]), date.fromisoformat(capital["end"])
    rates = daily_rates(control, start, end)
    daily = {r["date"]: r for r in control["sky_revenue_daily"]}
    rows = capital["allocations"]
    priced = {a for r in rows if r["cost_of_funds"] is not None and r["status"] != "excluded_from_cost"
              for a in venue_accounts(history, r["venue"])}
    excluded = {a for r in rows if r["status"] == "excluded_from_cost"
                for a in venue_accounts(history, r["venue"])} - priced
    lines, untraced = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    total = deductions = venue_deductions = ZERO
    sde = {v["venue_id"]: {x["block_date"]: D(str(x["cum_value"])) for x in v["daily"]}
           for v in control.get("sde_daily_breakdown", [])}
    expected = defaultdict(lambda: ZERO)
    for d, rate in rates.items():
        day = date.fromisoformat(d)
        (sky,) = [s for s in replay.daily_funding_bridge[day]["sources"] if s["kind"] == "sky"]
        if abs(D(sky["principal_not_in_accounts"])) > TOLERANCE:
            raise ValueError(f"{d}: Sky principal not held by any account "
                             f"({sky['principal_not_in_accounts']}); the stock bridge does not close")
        if D(str(daily[d]["utilized"])) < 0:
            raise ValueError(f"{d}: negative utilized debt; the settlement rate is undefined")
        held = {a: f["sky_principal"] for a, f in replay.daily_funding[day].items()
                if not a.startswith("financing:")}
        if abs(sum(held.values(), ZERO) - D(sky["selected_principal"])) > TOLERANCE:
            raise ValueError(f"{d}: allocation accounts do not match the funding bridge")
        if abs(sum(outside[d].values(), ZERO) - D(sky["financing_principal"])
               - D(sky["other_principal"])) > TOLERANCE:
            raise ValueError(f"{d}: accounts outside allocations do not match the funding bridge")
        priced_gross = sum((p for a, p in held.items() if a in priced), ZERO) * rate
        excluded_gross = sum((p for a, p in held.items() if a in excluded), ZERO) * rate
        # Independently integrate the capped deductions, without using the
        # published cost, the split's daily totals or its pricing helper.
        for row in rows:
            if row["cost_of_funds"] is None or row["status"] == "excluded_from_cost":
                continue
            vid = row["venue"]
            principal = sum((held[a] for a in venue_accounts(history, vid)), ZERO)
            idle_usd = D(str(idle["daily"].get(vid, {}).get(d, 0)))
            applied = min(principal, idle_usd + sde.get(vid, {}).get(d, ZERO))
            venue_deductions += applied * rate
            expected[vid] += principal * rate - applied * rate
        lines["priced_gross"] += priced_gross
        lines["excluded_allocations"] += excluded_gross
        lines["unpriced_allocations"] += sum(held.values(), ZERO) * rate - priced_gross - excluded_gross
        for account, principal in outside[d].items():
            group = account.split(":", 1)[0]
            lines["group:" + group] += principal * rate
            if group == "unallocated":
                untraced[account] += principal * rate
        cum_debt, utilized = D(str(daily[d]["cum_debt"])), D(str(daily[d]["utilized"]))
        lines["debt_outside_capital_history"] += (cum_debt - D(sky["outstanding_principal"])) * rate
        deductions += (cum_debt - utilized) * rate
        total += D(str(daily[d]["daily_sky_rev"]))
    for row in rows:
        cost = row["cost_of_funds"]
        if cost is not None and abs(D(cost) - expected[row["venue"]]) > TOLERANCE:
            raise ValueError(f"{row['venue']}: venue cost differs from daily Sky funding less deductions")
    subtotal = sum((D(r["cost_of_funds"]) for r in rows if r["cost_of_funds"] is not None), ZERO)
    groups = {k.removeprefix("group:"): v for k, v in lines.items() if k.startswith("group:")}
    named = {"financing": "saver_interest_financing", "psm": "psm_custody", "unallocated": "untraced_outflows",
             "cctp": "bridge_transit", "rounding": "rounding"}
    prime_level = {
        **{label: groups.pop(group, ZERO) for group, label in named.items()},
        "other_accounts": sum(groups.values(), ZERO),
        "debt_outside_capital_history": lines["debt_outside_capital_history"],
        "unpriced_allocations": lines["unpriced_allocations"],
        "excluded_allocations": lines["excluded_allocations"],
        # Idle/SDE deductions charged to venues vs those the settlement deducts globally.
        "deduction_difference": venue_deductions - deductions,
    }
    if abs(subtotal + sum(prime_level.values(), ZERO) - total) > TOLERANCE:
        raise ValueError("Venue costs and prime-level lines do not add up to the global Sky cost")
    results = control["results"]
    reimbursement = D(str(results.get("susds_spread_reimbursement", 0)))
    net = D(str(results["sky_revenue"])) - D(str(results.get("sde_revenue", 0)))
    if abs(total - reimbursement - net) > TOLERANCE:
        raise ValueError("Daily Sky cost less sUSDS reimbursement differs from settlement cost")
    largest = sorted(untraced.items(), key=lambda kv: kv[1], reverse=True)[:10]
    return {
        "status": "known_limitations_not_distributed",
        # Preserve the pre-reimbursement September comparison basis.
        "global_borrowing_cost_usd": str(total),
        "susds_spread_reimbursement_usd": str(reimbursement),
        "net_borrowing_cost_usd": str(net),
        "priced_gross_usd": str(lines["priced_gross"]),
        "venue_deductions_usd": str(venue_deductions),
        "global_deductions_usd": str(deductions),
        "venue_cost_subtotal_usd": str(subtotal),
        "excess_deduction_credits_usd": str(sum((D(r.get("excess_deduction_credit") or 0) for r in rows), ZERO)),
        "prime_level_usd": {k: str(v) for k, v in prime_level.items()},
        "other_account_groups_usd": {k: str(v) for k, v in sorted(groups.items())},
        "largest_untraced_outflows": [{"account": a, "cost_usd": str(c)} for a, c in largest],
        "untraced_outflow_review_threshold_usd": str(UNTRACED_REVIEW_THRESHOLD),
    }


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
    replay, outside = replay_funding(history, start, end, a.snapshot, sha256(a.history))
    control = json.loads(a.control.read_text())
    result = split(capital, history, replay, control, idle)
    result["reconciliation"] = reconcile(result, history, replay, outside, control, idle)
    out = dict(ready, results=[result])
    out["savings_split"] = {"method": METHOD, "readiness_sha256": sha256(a.readiness),
                            "funding_snapshot_sha256": sha256(a.snapshot),
                            "outside_snapshot_sha256": sha256(outside_path(a.snapshot)),
                            "idle_sha256": sha256(a.idle)}
    out["source_sha256"] = {**ready["source_sha256"], **{p: sha256(p) for p in replay_sources()}}
    a.output.write_bytes(gzip.compress((json.dumps(out, indent=2) + "\n").encode(), mtime=0))
    a.markdown.write_text(markdown([result]))
    counts = {}
    for r in result["allocations"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(json.dumps({"statuses": counts, "reconciliation": result["reconciliation"]["prime_level_usd"]}),
          flush=True)


if __name__ == "__main__":
    main()
