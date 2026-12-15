"""D-272 indirect bridge, with separate positions, issuer claims and Sky debt.

This transforms reporting publications only. It never writes MSC amounts or
uses a cash reconciliation residual as an income/expense input.
"""

from decimal import Decimal, localcontext

from .model import amount, metric, total


def sky_obligation(cutoff):
    from ..msc_gross_ledger import manifest
    policy = manifest("v2")
    if not policy["coverage_start"] <= str(cutoff) <= policy["coverage_end"]:
        return metric(reason="Sky payable earning schedule outside reviewed coverage")
    rows = [c for r in policy["records"] for c in r["components"]["payable"]
            if c["recognition_date"][:7] == str(cutoff)[:7] and c["recognition_date"] <= str(cutoff)]
    with localcontext() as ctx:
        ctx.prec = 100
        result = metric(sum((Decimal(r["amount"]) for r in rows), Decimal(0)) if rows else None,
                        recognition="accrual", refs=sorted({r["source"] for r in rows}),
                        reason="Approved payable components by earning month; spell reclassification excluded")
    return result


def apply(metrics, source, income, ledger, cutoff):
    month = str(cutoff)[:7]
    periods = [p for p in income.get("issuer_periods", []) if p["month"] == month and p["through"] == str(cutoff)]
    programs = periods[0]["programs"] if len(periods) == 1 else {}
    claims = []
    for key in ("pyusd", "rlusd"):
        p = programs.get(key, {})
        good = p.get("basis") == "issuer_observed_payment_period_daily_accrual.v1" and p.get("status") == "available"
        claims.append((key, -1, metric(
            Decimal(p["closing_receivable_usd"]) - Decimal(p["opening_receivable_usd"]) if good else None,
            recognition="accrual", quality="estimate",
            refs=[p["payment_digest"]] if good else [],
            reason="Change in receipt-period issuer receivable; awaiting the next payment if incomplete")))
    # USDG's eight-hour rewards have no unreceived accrual on this policy.
    metrics["issuer-rewards-noncash"] = total(claims)
    issuer_change = metrics["issuer-rewards-noncash"]
    # Allocation revenue includes these noncash claims, reversed separately.
    terms = [("statement.interest", -1, source("statement.interest")),
             ("anchorage", 1, source("investment.anchorage")),
             ("curator-shares", -1, source("fees.curator")),
             ("stable-reserve-fees", -1, source("fees.sparklend")),
             ("nonstable-reserve-fees", 1, source("fees.sparklend.nonstable")),
             ("issuer-claim-reversal", -1, issuer_change)]
    ids = {r["id"] for r in income["lines"]}
    # These independently reconstructed treasury streams already have their
    # own income-to-cash reversal and authenticated operating receipts.
    from ..spark_maple_direct import EVENT as maple_event, METRIC as maple_direct

    for key in ("investment.sky_staking", "investment.steakhouse_usdc", maple_direct):
        if key in ids:
            terms.append((key, 1, source(key)))
    metrics["allocation-yield-kept"] = metric(reason="Allocation revenue source unavailable; cannot infer retained yield from exclusions") if amount(source("statement.interest")) is None else total(terms,
        reason="Retained allocation yield, curator shares and stable reserve spTokens; cash and issuer receivables excluded")
    metrics["sky-settlement-noncash"] = sky_obligation(cutoff)
    # Income includes the authenticated direct receipts. Deduct them from
    # external cash receipts only when the corresponding income was selected.
    from ..spark_anchorage_receipt_interest import records as remittances

    reviewed_interest = {
        f"{r['chain']}:{r['tx_hash']}:{r['log_index']}" for r in remittances()
    }
    anchorage_refs = source("investment.anchorage").get("source_paths", [])
    maple_refs = source(maple_direct).get("source_paths", []) if maple_direct in ids else []
    already_in_income = [
        e for e in ledger["entries"] if e["line_id"] == "external-receipts" and (
            (e["id"].endswith(":loan-interest") and (
                e.get("source_event_id") not in reviewed_interest or e["source_event_id"] in anchorage_refs
            ))
            or (e.get("source_event_id") == maple_event and maple_event in maple_refs)
        )
    ]
    if already_in_income:
        removed = sum((Decimal(e["amount_usd"]) for e in already_in_income), Decimal(0))
        metrics["external-receipts"] = total([
            ("observed-external", 1, metrics["external-receipts"]),
            ("receipts-already-in-net-income", -1, metric(removed, refs=[e["id"] for e in already_in_income])),
        ])
    return metrics
