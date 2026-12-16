"""Spark D-215. Roll operating payables from the December 2025 close."""

from calendar import monthrange

from .cash_flow.model import amount, metric, total

POLICY = {
    "version": "spark-operating-payables.v1",
    "opening": "1002175.67",
    "source": "accounting-reference@afd038b D-215, December 2025 closing operating accrual",
    # Negative flows included in expenses-paid which settle other obligations.
    "excluded_payments": {
        "2026-02": ["Grove revenue share", "78394"],
        "2026-07": ["D-248 cash settlement of token award", "1260870.02"],
    },
}


def project(month, periods, cash_lines, policy):
    if policy != POLICY or not month.startswith("2026-"):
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
        # Legacy cash documents included the Grove payment in operating cash.
        # New documents already separate it, so do not add it back twice.
        partner = cash_lines.get("partner-share-paid", {}).get("values", {}).get(key)
        if key == "2026-02" and amount(partner) is not None:
            continue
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
