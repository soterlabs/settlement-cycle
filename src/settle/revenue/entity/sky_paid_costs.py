"""D-283: a Prime Agent's cost that Sky paid and a settlement took back.

The Prime Agent's expense falls in the month Sky pays the outside party. It is
owed to Sky until the month the settlement covers, then netted in the
settlement, so no expense is paid in cash. Spark's (114,650, September 2025)
falls before 2026.
"""

from decimal import Decimal

SOURCE = "https://github.com/soterlabs/accounting-reference/blob/505f039/Decisions.md"
DECISION = "accounting-reference:D-283"
COSTS = {
    "grove": [
        dict(
            month="2026-04",
            amount="34902",
            # The Sheet books it in External services (F1 L12.1) without a
            # split; the first child takes it.
            line="expenses.external_services.engineering",
            paid="2026-04-21",
            payer="Demand Side Buffer 0x5e2fec3a3c4e63a422e45c1bb83edb3a5ad0543b",
            payee="0x761cc954e2d968ac105f14794b25927a3b6216f4",
            tx="ethereum:0xf8273454daf26b46df7f247a94405427d43fd1ae7916553dcf21368f54dd463d",
            settled="MSC #10 (June 2026): Demand-side Buffer Repayment -34,902 USDS",
            settled_month="2026-06",
        )
    ],
}


def apply(data):
    """Add the costs to the expense line, its parents and the total."""
    costs = COSTS.get(data["prime"], [])
    if not costs:
        return data
    lines = {r["id"]: r for r in data["lines"]}
    for cost in costs:
        key = cost["line"]
        while key:
            values = lines[key]["values"]
            if values[cost["month"]] is None:
                raise ValueError("A Sky-paid cost needs the month's expenses")
            values[cost["month"]] = str(Decimal(values[cost["month"]]) + Decimal(cost["amount"]))
            key = lines[key]["parent"]
        total = lines["expenses.total"]["values"]
        total[cost["month"]] = str(Decimal(total[cost["month"]]) + Decimal(cost["amount"]))
    data["source"]["sky_paid_costs"] = dict(decision=DECISION, reference=SOURCE, costs=costs)
    return data
