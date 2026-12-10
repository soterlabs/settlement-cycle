"""Keel's approved initial measurement and independent earned/paid ledger.

The initial measurement is the reference's reviewed D-221 policy at commencement,
not a monthly balancing entry. No opening or closing statement number is copied.
"""

from copy import deepcopy

from ..verification import digest
from .project import combine, known, signed


def opening(config, evidence, debt):
    from .build import cash_rows, row

    rule = config["opening_measurement"]
    if (
        rule["method"] != "prelaunch_cash_less_measured_debt"
        or evidence["cutoff"] != rule["cutoff"]
    ):
        raise ValueError("Initial Keel measurement date/method differs")
    placeholders = [
        row(k, k, known("0"))
        for k in ("statement.net_income", "statement.net_revenue", "statement.noninterest_expense")
    ]
    cash, _, _ = cash_rows(evidence, placeholders, config, {"records": []})
    measured = next(r["metric"] for r in cash if r["id"] == "measured-cash")
    result = combine([measured, signed(debt, -1)])
    result.update(
        quality="estimate",
        recognition="closing_balance",
        basis="one_time_prelaunch_net_asset_measurement_D221",
        source_paths=[digest(evidence), digest(rule), *debt["source_paths"]],
    )
    result["evidence"] = dict(
        policy=rule,
        cash={
            chain: {k: raw.get(k) for k in ("pins", "balances", "status")}
            for chain, raw in evidence["chains"].items()
        },
        cash_equivalent_getters=evidence.get("cash_valuations", {}),
        debt=deepcopy(debt),
    )
    return result


def balance(rows, income_by_month, native_months, cutoff, config):
    from .build import row, subtotal

    result = deepcopy(rows)
    indexed = {r["id"]: r for r in result}
    month = config["opening_cutoff"][:7]
    initial = native_months.get(month, {}).get("opening_equity") or known(
        reason="Independent initial Keel measurement unavailable", recognition="closing_balance"
    )
    indexed["equity.retained"]["metric"] = deepcopy(initial)
    terms = []
    for key, income in sorted(income_by_month.items()):
        if key <= month or key > str(cutoff)[:7]:
            continue
        cells = {r["id"]: r["metric"] for r in income}
        terms += [
            cells["statement.demand"],
            signed(
                native_months.get(key, {}).get("cash_ledger", {}).get("received")
                or known(reason="Sky receipt ledger unavailable"),
                -1,
            ),
        ]
    receivable = combine(terms) if terms else known("0", refs=[config["revision"]])
    receivable["recognition"] = "closing_balance"
    receivable["basis"] = (
        "posted_earned_entitlements_less_actual_settlement_receipts_no_writeoff_inferred"
    )
    result.append(
        row(
            "assets.sky_receivable",
            "Receivable from Sky",
            receivable,
            parent="assets.other",
            depth=2,
            aggregation="last",
        )
    )
    subtotal(
        result,
        "assets.other",
        "Receivable from Sky",
        [("assets.sky_receivable", 1)],
        aggregation="last",
    )
    # D-099/D-101: Sky pays the excluded operating entities; there is no own
    # operating-expense accrual or allocation liability in this approved scope.
    indexed["liabilities.other"]["metric"] = known(
        "0", recognition="closing_balance", refs=[config["revision"]]
    )
    for r in result:
        if r.get("components"):
            values = {v["id"]: v["metric"] for v in result}
            r["metric"] = combine([signed(values[c["id"]], c["sign"]) for c in r["components"]])
    return result
