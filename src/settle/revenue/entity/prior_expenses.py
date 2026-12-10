"""Independent pre-launch expense roll-forward from authored expense records."""

import json
from datetime import date
from decimal import Decimal
from importlib.resources import files

from ..verification import digest
from .project import combine, inactive, known, signed

ROOTS = ("expenses.operating", "expenses.incentives", "expenses.distribution", "expenses.other")


def load():
    source = json.loads(files(__package__).joinpath("inputs", "prior-expenses.v1.json").read_text())
    if (
        source.get("schema_version") != "authored-prior-expenses.v1"
        or source.get("quality") != "estimate"
    ):
        raise ValueError("Prior expense input scope differs")
    for records in source["primes"].values():
        seen = set()
        for r in records:
            if r["month"] >= "2026-01" or (r["month"], r["line"]) in seen:
                raise ValueError("Invalid prior expense period or duplicate")
            seen.add((r["month"], r["line"]))
            if r["amount"] is not None and not Decimal(r["amount"]).is_finite():
                raise ValueError("Invalid prior expense amount")
    return source


def prelaunch(config, cutoff, expense):
    policy = config["opening_earnings"]
    through = date.fromisoformat(policy["through"])
    if cutoff < through:
        return inactive("Before the independent opening statement")
    source = load()
    cells = [
        known(r["amount"], quality="estimate", refs=[digest(source)])
        for r in source["primes"][config["prime"]]
        if policy["from"][:7] <= r["month"] <= str(through)[:7] and r["line"] in ROOTS
    ]
    for row in expense["lines"]:
        if row["id"] not in ROOTS:
            continue
        for month, value in row["values"].items():
            if month <= str(through)[:7]:
                cells.append(known(value, quality="estimate", refs=[digest(expense)]))
    value = signed(combine(cells), -1)
    value["recognition"] = "closing_balance"
    value["basis"] = "independent_authored_prelaunch_expense_rollforward"
    return value
