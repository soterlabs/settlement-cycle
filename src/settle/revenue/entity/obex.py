"""Obex's allocation-system perimeter: native Maple revenue, no operating-company costs."""

from copy import deepcopy

from .demand import rows as demand_rows
from .project import known


def rows(base, cutoff, config):
    from .build import row, subtotal

    month = str(cutoff)[:7]
    result = demand_rows(base, cutoff, config)[:2]
    import calendar

    posted = config.get("posted_demand", {}).get(month)
    if posted and cutoff.day == calendar.monthrange(cutoff.year, cutoff.month)[1]:
        # Obex has only the treasury agent rate. Corrections change its
        # entitlement, not an invented distribution-reward programme.
        for r in result:
            r["metric"] = known(
                posted["value"] if r["id"] == "demand.agent_rate" else "0",
                refs=[posted["source_hash"]],
            )
    subtotal(result, "statement.demand", "Demand-side revenue", [(r["id"], 1) for r in result])
    # These are absent by this explicitly approved allocation-system scope,
    # not unobserved operating-company revenue or principal gains.
    for key, label in [
        ("revenue.curator_fees", "Curator fees"),
        ("revenue.other_rewards", "Other incentives and rewards received"),
        ("statement.gains", "Net gains on non-stable assets"),
        ("funding.savings", "Savings vaults liability"),
    ]:
        result.append(
            row(
                key,
                label,
                known("0", refs=["configuration:Obex D-267 allocation-system-only scope"]),
            )
        )
    subtotal(
        result, "statement.noninterest_income", "Noninterest revenue", [("statement.demand", 1)]
    )
    indexed = {r["id"]: r for r in base["lines"]}
    for key, label in [
        ("investment.maple_syrup_usdc", "Maple syrupUSDC"),
        ("funding.sky.net", "Base rate"),
    ]:
        cell = deepcopy(indexed.get(key, {}).get("values", {}).get(month) or known())
        cell.setdefault("quality", "supported")
        result.append(row(key, label, cell))
    subtotal(
        result,
        "statement.investment_income",
        "Allocation revenue",
        [("investment.maple_syrup_usdc", 1)],
    )
    subtotal(result, "statement.cost_of_capital", "Cost of capital", [("funding.sky.net", 1)])
    subtotal(
        result,
        "statement.net_interest_income",
        "Net interest income",
        [("statement.investment_income", 1), ("statement.cost_of_capital", -1)],
    )
    subtotal(
        result,
        "statement.net_revenue",
        "Total net revenue",
        [("statement.noninterest_income", 1), ("statement.net_interest_income", 1)],
    )
    return result
