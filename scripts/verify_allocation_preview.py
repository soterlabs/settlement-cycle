#!/usr/bin/env python3
"""Independent arithmetic check of a monthly allocation publication document.

Recomputes each published field from the settlement control's venue revenue
and the document's own cost/exposure, without importing settle code, so a bug
in the yield builder cannot also hide in its check. The automated monthly job
publishes only when ``problems`` and ``control_venues_without_row`` are empty;
the latter covers reporting-only holdings as well as settled venues.

    python scripts/verify_allocation_preview.py <preview.json> <provenance.json>
"""
import json
import sys
from decimal import Decimal as D
from decimal import localcontext

# D4 (2026-12-16): an untraced outflow this large is reviewed before publication.
UNTRACED_REVIEW_THRESHOLD = D(1_000_000)


def _apy(r, days):
    # (1 + r) ** (365 / days) - 1 via exp/ln in Decimal
    return ((D(1) + r).ln() * D(365) / D(days)).exp() - 1


def verify(doc, control):
    with localcontext() as ctx:
        ctx.prec = 60
        days = doc["period"]["days"]
        rev = {v["venue_id"]: v for v in control["venue_breakdown"]}
        problems, total_cost = [], D(0)
        for row in doc["allocations"]:
            v = row["venue_id"]
            c = rev.get(v)
            cost = None if row["borrowing_cost_usd"] is None else D(row["borrowing_cost_usd"])
            if cost is not None:
                total_cost += cost
            if c is not None and row["gross_revenue_usd"] is not None:
                gross = D(c["actual_revenue"]) + D(c["external_revenue"])
                if abs(gross - D(row["gross_revenue_usd"])) > D("1e-12"):
                    problems.append(f"{v}: gross {row['gross_revenue_usd']} != control {gross}")
                if abs(D(c["revenue"]) - D(row["prime_retained_revenue_usd"])) > D("1e-12"):
                    problems.append(f"{v}: retained != control revenue")
            if row["net_pnl_usd"] is not None:
                if cost is None:
                    problems.append(f"{v}: net P&L present without a borrowing cost")
                elif abs(D(row["net_pnl_usd"]) - (D(row["prime_retained_revenue_usd"]) - cost)) > D("1e-20"):
                    problems.append(f"{v}: net != retained - cost")
            avg = row["average_yield_exposure_usd"]
            for profit, mret, ap in (
                (row["gross_revenue_usd"], row["gross_monthly_return"], row["gross_apy"]),
                (row["net_pnl_usd"], row["net_monthly_return"], row["net_apy"]),
            ):
                if profit is None or avg is None or D(avg) <= 0:
                    if ap is not None:
                        problems.append(f"{v}: APY present without positive exposure/profit")
                    continue
                r = D(profit) / D(avg)
                if mret is None or abs(r - D(mret)) > D("1e-20"):
                    problems.append(f"{v}: monthly return {mret} != {r}")
                elif ap is None or abs(_apy(r, days) - D(ap)) > D("1e-18"):
                    problems.append(f"{v}: APY {ap} != {_apy(r, days)}")
        if "reconciliation" in doc:
            problems.extend(_reconciliation_problems(doc["reconciliation"], total_cost, control))
        elif doc["prime"] == "spark" and doc["month"] >= "2026-10":
            problems.append("reconciliation: a Spark document from October 2026 must reconcile its global cost")
        # Every holding the settlement reports, reporting-only ones included
        # (e.g. Spark's Savings vaults such as S63), keeps a row, even one
        # without figures: the yields page lists every venue.
        reported = set(rev) | {v["venue_id"] for v in control.get("reporting_only_breakdown", [])}
        missing = sorted(reported - {r["venue_id"] for r in doc["allocations"]})
        global_cost = D(control["results"]["sky_revenue"]) - D(control["results"].get("sde_revenue", 0))
        return {
            "prime": doc["prime"], "month": doc["month"], "rows": len(doc["allocations"]),
            "rows_with_cost": sum(r["borrowing_cost_usd"] is not None for r in doc["allocations"]),
            "rows_with_net_apy": sum(r["net_apy"] is not None for r in doc["allocations"]),
            "known_allocation_cost": str(round(total_cost, 2)),
            "global_borrowing_cost_ex_sde": str(round(global_cost, 2)),
            "unallocated_difference": str(round(global_cost - total_cost, 2)),
            "control_venues_without_row": missing,
            "statuses": sorted({f"{r['yield_status']}/{r['borrowing_cost_status']}" for r in doc["allocations"]}),
            "problems": problems,
        }


def _reconciliation_problems(rec, total_cost, control):
    """Check daily cost, capped deductions and the settlement reimbursement."""
    problems = []
    global_cost = sum((D(str(r["daily_sky_rev"])) for r in control["sky_revenue_daily"]), D(0))
    if abs(D(rec["global_borrowing_cost_usd"]) - global_cost) > D("1e-6"):
        problems.append(f"reconciliation: global cost {rec['global_borrowing_cost_usd']} != control {global_cost}")
    if abs(D(rec["venue_cost_subtotal_usd"]) - total_cost) > D("1e-12"):
        problems.append(f"reconciliation: venue subtotal {rec['venue_cost_subtotal_usd']} != rows {total_cost}")
    venue_deductions = D(rec["venue_deductions_usd"])
    if abs(D(rec["priced_gross_usd"]) - venue_deductions - total_cost) > D("1e-6"):
        problems.append("reconciliation: venue costs differ from gross financing less capped deductions")
    if abs(venue_deductions - D(rec["global_deductions_usd"])
           - D(rec["prime_level_usd"]["deduction_difference"])) > D("1e-6"):
        problems.append("reconciliation: deduction difference disagrees with the daily deductions")
    results = control["results"]
    reimbursement = D(str(results.get("susds_spread_reimbursement", 0)))
    net = D(str(results["sky_revenue"])) - D(str(results.get("sde_revenue", 0)))
    if (abs(D(rec["susds_spread_reimbursement_usd"]) - reimbursement) > D("1e-6")
            or abs(D(rec["net_borrowing_cost_usd"]) - net) > D("1e-6")
            or abs(global_cost - reimbursement - net) > D("1e-6")):
        problems.append("reconciliation: sUSDS reimbursement or net borrowing cost differs from settlement")
    lines = sum((D(v) for v in rec["prime_level_usd"].values()), D(0))
    if abs(total_cost + lines - global_cost) > D("1e-6"):
        problems.append(f"reconciliation: venue costs + prime-level lines {total_cost + lines} != {global_cost}")
    for row in rec["largest_untraced_outflows"]:
        if D(row["cost_usd"]) >= UNTRACED_REVIEW_THRESHOLD:
            problems.append(f"untraced outflow {row['account']} costs {row['cost_usd']} "
                            f">= {UNTRACED_REVIEW_THRESHOLD}: review before publication")
    return problems


def passes(report):
    return not report["problems"] and not report["control_venues_without_row"]


def main():
    preview, control = (json.load(open(p)) for p in sys.argv[1:3])
    if len(preview) != 1:
        raise SystemExit("expected exactly one document in the preview")
    report = verify(preview[0], control)
    print(json.dumps(report, indent=1))
    raise SystemExit(0 if passes(report) else 1)


if __name__ == "__main__":
    main()
