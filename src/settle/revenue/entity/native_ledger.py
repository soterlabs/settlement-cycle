"""Independent earned/paid roll-forwards; no balance-sheet balancing entries."""

from copy import deepcopy
from decimal import Decimal

from ..verification import digest
from .project import amount, combine, known, signed


def cash_facts(config, evidence, native, payments):
    from .build import cash_rows, row

    placeholders = [
        row(k, k, known("0"))
        for k in [
            "statement.net_income",
            "statement.net_revenue",
            "statement.noninterest_expense",
            "expenses.stablecoin",
        ]
    ]
    _, events, coverage = cash_rows(evidence, placeholders, config, payments, native)
    complete = not coverage["missing_chains"] and not coverage["partial_chains"]

    def flow(key, direction):
        missing = any(
            e["line_id"] == "unclassified" and ((Decimal(e["amount_usd"]) > 0) == (direction > 0))
            for e in events
        )
        return known(
            sum((Decimal(e["amount_usd"]) for e in events if e["line_id"] == key), Decimal(0)),
            complete=complete and not missing,
            recognition="receipt",
            refs=[digest(events)],
        )

    return dict(
        received=flow("sky-demand-receipts", 1),
        operating_paid=flow("expenses-paid", -1),
        events=events,
        source_capture_hash=digest(evidence),
    )


def skybase_opening(config, native_months):
    fact = next((v["direct_dr"] for v in native_months.values() if v.get("direct_dr")), None)
    dr = (
        known(fact["opening_2026"], quality="estimate", refs=[fact["evidence_hash"]])
        if fact
        else known(reason="Pre-2026 referral earning evidence unavailable")
    )
    prior = [
        known(v["value"], refs=v["source_refs"])
        for m, v in config.get("historical_gar", {}).items()
        if m < "2026-01"
    ]
    gar = combine(prior) if prior else known(reason="Pre-2026 GAR earning bases unavailable")
    opening = combine([dr, gar])
    opening["recognition"] = "closing_balance"
    return opening


def skybase_balance(balance, income_by_month, native_months, cutoff, config):
    """Receivables = earned minus paid; payables = expense incurred minus paid."""
    from .build import row, subtotal

    result = deepcopy(balance)
    cells = {r["id"]: r for r in result}
    opening = skybase_opening(config, native_months)
    revenue = [opening]
    expense = []
    for month, rows in sorted(income_by_month.items()):
        if month > str(cutoff)[:7]:
            continue
        indexed = {r["id"]: r["metric"] for r in rows}
        revenue.append(indexed["statement.demand"])
        expense.append(indexed["expenses.operating"])
        ledger = native_months.get(month, {}).get("cash_ledger", {})
        revenue.append(
            signed(ledger.get("received") or known(reason="Sky receipt ledger unavailable"), -1)
        )
        expense.append(
            ledger.get("operating_paid") or known(reason="Operating payment ledger unavailable")
        )
    ar = combine(revenue)
    ap = combine(expense)
    ar["recognition"] = "closing_balance"
    # Preserve the uncertainty on both sides when the underlying accrual
    # roll-forward is partial. A known credit belongs in prepaid expenses.
    net_expense = amount(ap)
    split = dict(
        complete=ap["status"] == "available",
        recognition="closing_balance",
        refs=ap["source_paths"],
        quality=ap["quality"],
        reason=ap["reason"],
    )
    prepaid = known(max(-net_expense, Decimal(0)) if net_expense is not None else None, **split)
    payable = known(max(net_expense, Decimal(0)) if net_expense is not None else None, **split)
    treasury = native_months.get(str(cutoff)[:7], {}).get("treasury", {})
    position = deepcopy(
        treasury.get("closing") or known(reason="Closing treasury investment unavailable")
    )
    position["recognition"] = "closing_balance"
    result.append(
        row(
            "assets.sky_receivable",
            "Receivable from Sky",
            ar,
            parent="assets.other",
            depth=2,
            aggregation="last",
        )
    )
    result.append(
        row(
            "assets.treasury",
            "Pendle treasury investments",
            position,
            parent="assets.other",
            depth=2,
            aggregation="last",
        )
    )
    result.append(
        row(
            "assets.prepaid_expenses",
            "Prepaid expenses",
            prepaid,
            parent="assets.other",
            depth=2,
            aggregation="last",
        )
    )
    subtotal(
        result,
        "assets.other",
        "Other assets and receivables",
        [("assets.sky_receivable", 1), ("assets.treasury", 1), ("assets.prepaid_expenses", 1)],
        aggregation="last",
    )
    cells["liabilities.other"]["metric"] = payable
    cells["liabilities.other"]["label"] = "Expenses accrued, not yet paid"
    cells["equity.retained"]["metric"] = opening
    for spec in result:
        if spec.get("components"):
            indexed = {r["id"]: r["metric"] for r in result}
            spec["metric"] = combine(
                [signed(indexed[c["id"]], c["sign"]) for c in spec["components"]]
            )
    return result
