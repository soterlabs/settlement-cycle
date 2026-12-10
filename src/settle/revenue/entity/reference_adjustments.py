"""Reproduce the reviewed adjustments to the retained historical statements."""

from decimal import Decimal

SOURCE = "https://github.com/soterlabs/accounting-reference/blob/0fa4450dfabfe816147c463e9105f7be079f7765/Build/raw"

# Non-cash settlement mints excluded from net cash debt draws. These are source
# inputs from the cited ledgers. Payables and yield come from the retained rows.
SETTLEMENT_MINTS = {
    "obex": {
        "2025-11": 0, "2025-12": 0, "2026-01": 0, "2026-02": 1768819,
        "2026-03": 4044197, "2026-04": 2075648, "2026-05": 1969499,
        "2026-06": 2461845, "2026-07": 3450783, "2026-08": 2535968,
        "2026-09": 1631729,
    },
    "osero": {"2026-07": 0, "2026-08": 497, "2026-09": 7006},
}

# Confirmed awards within the reviewed historical window. The expense dates
# follow the award approvals. The cash statement already captures their payments
# in July and October, including the three $1 instalments in October.
SKYBASE_AWARDS = {"2026-07": 100000, "2026-09": 10000 + 5000 + 2500}


def find(rows, key):
    return next(row for row in rows if row.get("id") == key)


def add_child(rows, parent, key, label, reference, **cells):
    group = find(rows, parent)
    last_child = find(rows, group["formula"].removeprefix("sum:").split(",")[-1])
    group["formula"] += "," + key
    rows.insert(rows.index(last_child) + 1, {
        "id": key, "label": label, "kind": "child", "sources": [reference], **cells,
    })


def apply(model, prime):
    if prime in SETTLEMENT_MINTS:
        cash = model["cash_flow"]["rows"]
        venue = "L7.V1" if prime == "obex" else "L7.O1"
        add_child(cash, "r5", "r9a", "Allocation yield kept in positions",
                  f"{SOURCE}/{prime}/statements_by_month.json", formula=f"expr:-{{{venue}}}")
        balance = model["balance_sheet"]
        payable = find(balance["rows"], "ap.sky")["values"]
        periods = balance["periods"]
        amounts = {}
        for month, minted in SETTLEMENT_MINTS[prime].items():
            prior = periods[periods.index(month) - 1]
            amounts[month] = payable[month] - payable[prior] + minted
        ledger = "vault_flows.json" if prime == "obex" else "settlements.json"
        add_child(cash, "r15", "r18a", "Settlement amounts owed to Sky",
                  f"{SOURCE}/{prime}/{ledger}", values=amounts)
    elif prime == "skybase":
        apply_skybase_awards(model)


def apply_skybase_awards(model):
    source = f"{SOURCE}/skybase/reference/bug_bounties.json"
    income = model["income_statement"]
    add_child(income["rows"], "L12", "L12.5", "Bug bounties", source,
              values={month: SKYBASE_AWARDS.get(month, 0) for month in income["periods"]})
    cash = model["cash_flow"]
    booked = find(cash["rows"], "r16")
    paid = find(cash["rows"], "r17")["values"]
    balance = model["balance_sheet"]["rows"]
    other = find(balance, "oa.other")
    payable = find(balance, "ap.exp")
    retained = find(balance, "re")
    expense_balance = awards = Decimal(0)
    for month in cash["periods"]:
        expense_balance += (booked["values"].get(month) or 0) + (paid.get(month) or 0)
        award = SKYBASE_AWARDS.get(month, 0)
        awards += award
        if award:
            booked["values"][month] += award
        if awards:
            old_prepayment = max(-expense_balance, Decimal(0))
            new_prepayment = max(-expense_balance - awards, Decimal(0))
            other["values"][month] += new_prepayment - old_prepayment
            payable["values"][month] += max(expense_balance + awards, Decimal(0)) - max(expense_balance, Decimal(0))
            retained["values"][month] -= awards
    for row in (booked, other, payable, retained):
        row["sources"] = [source]
