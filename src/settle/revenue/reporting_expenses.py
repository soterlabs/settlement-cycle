"""Versioned provisional expense input shared by statements and margins.

Imported without changing the reporting-dashboard workbook assumptions. This is
not a settlement expense or an assertion that budget values are actuals.
"""

import hashlib
import json
from copy import deepcopy
from decimal import Decimal
from importlib.resources import files

from .financial import metric
from .statement_rollups import combine

ROOTS = ("expenses.operating", "expenses.incentives", "expenses.distribution", "expenses.other")


def _spark_user_campaigns(data):
    path = "spark-spk-user-campaigns-2026.v1.json"
    source = json.loads(files("settle.revenue").joinpath(path).read_text())
    rows = {row["id"]: row for row in data["lines"]}
    incentives = rows["expenses.prime_token"]
    parent = incentives["parent"]
    for campaign in source["user_campaigns"].values():
        for month, value in campaign.items():
            value = Decimal(value)
            if not value.is_finite() or value <= 0:
                raise ValueError("Invalid Spark user campaign expense")
            for key in ("expenses.prime_token", parent, "expenses.total"):
                values = rows[key]["values"]
                if values[month] is None:
                    raise ValueError("Spark user campaign month has no base expense input")
                values[month] = str(Decimal(values[month]) + value)
    data["id"] = "spark-expenses-2026.v2"
    data["source"]["user_campaigns"] = {
        "input": path,
        "reference": source["source"],
        "methodology": source["methodology"],
        "months": sorted(
            {month for campaign in source["user_campaigns"].values() for month in campaign}
        ),
    }


def snapshot(prime, year, revision=None):
    from .entity.config import SUPPORTED, expenses

    if prime in SUPPORTED and year == 2026:
        data = expenses(prime)
        if data is None:
            raise ValueError("Expense source not supplied for this prime")
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        # Earlier revisions: before D-283's Sky-paid costs, then the workbook alone.
        for earlier in (dict(sky_paid=False), dict(original=True)):
            if revision is not None and revision != ref and prime in {"grove", "osero"}:
                data = expenses(prime, **earlier)
                ref = hashlib.sha256(
                    json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
                ).hexdigest()
        if revision is not None and revision != ref:
            raise ValueError("Unknown expense revision")
        return dict(schema_version="reporting-expenses.v1", revision_id=ref, snapshot=data)
    if (prime, year) != ("spark", 2026):
        raise ValueError("Expense input currently supports Spark 2026")
    data = json.loads(files("settle.revenue").joinpath("spark_expenses_2026.v1.json").read_text())
    # Same ordered JSON serialization as the original dashboard snapshot hash.
    ref = hashlib.sha256(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    if revision != ref:
        _spark_user_campaigns(data)
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    if revision != ref:
        from .spark_stablecoin_incentives import apply as apply_incentives

        data = apply_incentives(data)
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    if revision != ref:
        from .november_expenses import supplement

        data = supplement(data)
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    if revision != ref:
        from .spk_margin import market_inputs

        data["source"]["spk_margin_monthly_close_mean"] = market_inputs()
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    if revision != ref:
        from .spark_liquidity_tokens import apply as apply_liquidity_tokens

        data = apply_liquidity_tokens(data)
        ref = hashlib.sha256(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    if revision is not None and revision != ref:
        raise ValueError("Unknown expense input revision")
    lookup = {r["id"]: r for r in data["lines"]}
    if len(lookup) != len(data["lines"]):
        raise ValueError("Duplicate expense line")
    for row in data["lines"]:
        children = (
            [lookup[k] for k in ROOTS]
            if row["id"] == "expenses.total"
            else [x for x in data["lines"] if x["parent"] == row["id"]]
        )
        for month, value in row["values"].items():
            if value is not None and not Decimal(value).is_finite():
                raise ValueError("Nonfinite expense")
            if children:
                complete = all(x["values"][month] is not None for x in children)
                if complete != (value is not None):
                    raise ValueError("Expense subtotal coverage differs")
                if complete and abs(
                    sum(Decimal(x["values"][month]) for x in children) - Decimal(value)
                ) > Decimal(".01"):
                    raise ValueError("Expense subtotal differs")
    return dict(schema_version="reporting-expenses.v1", revision_id=ref, snapshot=data)


def monthly(statement, period, source):
    """Sum disjoint leaves, including API contributor compensation exactly once."""
    month = period["key"]
    import calendar

    end = f"{month}-{calendar.monthrange(int(month[:4]), int(month[5:]))[1]:02}"
    data, ref = source["snapshot"], source["revision_id"]
    campaigns = data["source"].get("user_campaigns", {})
    rows = {r["id"]: deepcopy(r) for r in data["lines"]}
    contributor = next(
        (r for r in statement["lines"] if r["id"] == "expenses.compensation.spk"), None
    )
    if contributor and not data.get("includes_contributor_compensation"):
        rows[contributor["id"]] = dict(
            id=contributor["id"], parent="expenses.compensation", values={}
        )
    launch = next((r for r in statement["lines"] if r["id"] == "expenses.launch_liquidity"), None)
    if launch:
        rows[launch["id"]] = dict(id=launch["id"], parent="expenses.other", values={})
    memo = {}

    def build(key):
        if key in memo:
            return memo[key]
        row = rows[key]
        children = (
            list(ROOTS)
            if key == "expenses.total"
            else [k for k, v in rows.items() if v["parent"] == key]
        )
        if period["state"] == "future" or (period.get("expected_cutoff") or "") < end:
            cell = metric(reason="monthly_expense_after_selected_cutoff")
        elif children:
            cell = combine([(k, 1, build(k)) for k in children])
        elif launch and key == launch["id"]:
            cell = deepcopy(launch["values"][month])
        elif contributor and key == contributor["id"]:
            cell = deepcopy(contributor["values"][month])
        else:
            cell = metric(
                row["values"].get(month),
                reason="expense_not_provided",
                basis="provisional_workbook_expense",
            )
            cell.update(
                quality="estimate",
                source_refs=[ref],
                period_start=month + "-01",
                period_end=end,
                source_paths=[
                    f"spark_expenses_2026.v1.json#{key}/{month}",
                    *(
                        [data["source"]["stablecoin_incentives"]["input"]]
                        if key == "expenses.stablecoin"
                        and month
                        in data["source"].get("stablecoin_incentives", {}).get("months", [])
                        else []
                    ),
                    *(
                        [campaigns["reference"]]
                        if key == "expenses.prime_token" and month in campaigns.get("months", ())
                        else []
                    ),
                ],
            )
        memo[key] = cell
        return cell

    for key in rows:
        build(key)
    # Always keep provisional budgeting/estimation visible, including subtotals.
    for cell in memo.values():
        cell["quality"] = "estimate"
    return memo
