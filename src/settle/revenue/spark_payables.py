"""Spark D-215. Roll operating payables from the December 2025 close."""

from calendar import monthrange

from .cash_flow.model import amount, metric, total

V1 = {
    "version": "spark-operating-payables.v1",
    "opening": "1002175.67",
    "source": "accounting-reference@afd038b D-215, December 2025 closing operating accrual",
    # Negative flows included in expenses-paid which settle other obligations.
    "excluded_payments": {
        "2026-02": ["Grove revenue share", "78394"],
        "2026-07": ["D-248 cash settlement of token award", "1260870.02"],
    },
}
# The Sheet's 31 Dec 2025 accrual at 505f039: +114,800.43. The signer wallet's
# payments are DevCo payments (D-168, -50,018.24, and its June 2025 return,
# +150,445.91), the Foundation pass-through is owed (D-270, +14,372.93), and the
# licence booked and paid nets -0.17 (D-040).
POLICY = {
    **V1,
    "version": "spark-operating-payables.v2",
    "opening": "1116976.10",
    "source": "accounting-reference@505f039 D-215, December 2025 closing operating accrual (D-168, D-270, D-040)",
}


def project(month, periods, cash_lines, policy):
    if policy not in (POLICY, V1) or not month.startswith("2026-"):
        raise ValueError("Unsupported operating payable policy")
    terms = [("opening", 1, metric(policy["opening"], quality="estimate", refs=[policy["source"]]))]
    refs = set()
    for i in range(1, int(month[-2:]) + 1):
        key = f"2026-{i:02}"
        period = next((p for p in periods if p["key"] == key), {})
        if period.get("sources", {}).get("cash"):
            refs.add(period["sources"]["cash"])
        for name in ("expenses-booked", "expenses-paid"):
            cell = cash_lines.get(name, {}).get("values", {}).get(key)
            if amount(cell) is None or (
                name == "expenses-booked" and cell["status"] != "available"
            ):
                return metric(reason=f"Missing {key} {name}", recognition="closing_balance")
            terms.append((key + ":" + name, 1, cell))
        if key in policy["excluded_payments"]:
            if (period.get("actual_cutoff") or "") < f"{key}-{monthrange(2026, i)[1]}":
                return metric(
                    reason="Payment exclusions require month end", recognition="closing_balance"
                )
            label, value = policy["excluded_payments"][key]
            terms.append((label, 1, metric(value)))
    result = total(terms, reason="Operating payments include partial cash classifications")
    if amount(result) < 0:
        return metric(reason="Review possible prepaid expense", recognition="closing_balance")
    result.update(
        recognition="closing_balance", basis="D-215 operating accrual", source_refs=sorted(refs)
    )
    return result
