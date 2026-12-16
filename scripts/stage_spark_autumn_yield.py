"""Restage the #390 snapshot with two closed-month changes, preserving other vintages."""

from copy import deepcopy
from decimal import Decimal

from scripts.stage_spark_partner import resum, stage
from settle.revenue.cash_flow.model import amount
from settle.revenue.financial import metric
from settle.revenue.spark_autumn_yield import KEY, MONTHS, evidence, monthly
from settle.revenue.spark_rlusd_conversion import METRIC
from settle.revenue.statement_rollups import combine
from settle.revenue.verification import digest

BASE = "bcabf04dafd4d4bb4d79d987e80a991e550e5ec8c5d4c6a74c16101deb6c5cdd"
FAMILY = "statement.family.susdc"


def shift(cell, delta, ref):
    field = "value" if cell["value"] is not None else "known_value"
    cell[field] = str(Decimal(cell[field]) + delta)
    cell["source_paths"].append(ref)


def amend(income, cash, balance):
    rows, cf, bs = ({r["id"]: r for r in doc["lines"]} for doc in (income, cash, balance))
    if KEY in rows:
        raise ValueError("sUSDC already included")
    leaf = dict(id=KEY, label="sUSDC", family="sUSDC", aggregation="leaf", values={})
    term = dict(id=KEY, sign=1)
    family = dict(
        id=FAMILY,
        label="sUSDC revenue",
        family="sUSDC",
        aggregation="subtotal",
        components=[term],
        values={},
    )
    income["lines"].extend([leaf, family])
    rows.update({KEY: leaf, FAMILY: family})
    rows["statement.interest"]["components"].append(term)
    layout = income["statement_rows"]
    pos = next(i for i, r in enumerate(layout) if r["id"] == METRIC)
    layout.insert(pos, dict(layout[pos], id=KEY, metric_id=KEY, label="sUSDC"))
    ref = digest(evidence())
    cumulative = Decimal(0)
    changed = [
        KEY,
        METRIC,
        FAMILY,
        "statement.family.rlusd",
        "statement.interest",
        "statement.net_interest",
        "statement.net_revenue",
        "statement.net_income",
    ]
    for p in income["periods"]:
        m = p["key"]
        cutoff = p["actual_cutoff"]
        delta = Decimal(0)
        anchor = rows[METRIC]["values"][m]
        if cutoff in MONTHS:
            if amount(rows[METRIC]["values"][m]) != 0:
                raise ValueError("Conversion result already included")
            for k in (KEY, METRIC):
                raw = monthly(cutoff, conversion=k == METRIC)
                rows[k]["values"][m] = dict(anchor, **raw, reason=None)
                delta += Decimal(raw["value"])
            opening, closing = evidence()["stocks"][MONTHS.index(cutoff) : MONTHS.index(cutoff) + 2]
            for period, stock in zip(
                ("2026-09", "2026-10") if m == "2026-10" else ("2026-10", "2026-11"),
                (opening, closing),
                strict=True,
            ):
                if amount(bs["position.pau_susdc"]["values"][period]) != Decimal(stock[-1]).scaleb(
                    -6
                ):
                    raise ValueError("sUSDC closing balance mismatch")
        elif m < "2026-10":
            leaf["values"][m] = dict(anchor, value="0", basis="Before first PAU deposit")
        else:
            leaf["values"][m] = metric(reason="Awaiting closed month vault evidence")
        for k in changed[2:]:
            r = rows[k]
            if k != FAMILY and m < "2026-10":
                if k == "statement.interest":
                    r["values"][m]["component_ids"].append(KEY)
                continue
            terms = r["components"]
            old = r["values"].get(m)
            cell = combine(
                [
                    (
                        t["id"],
                        t["sign"],
                        rows.get(t["id"], {})
                        .get("values", {})
                        .get(m, metric(reason="unclassified_component")),
                    )
                    for t in terms
                ]
            )
            if (
                old
                and k != "statement.family.rlusd"
                and abs(amount(cell) - amount(old) - delta) > Decimal("1e-40")
            ):
                raise ValueError(f"Unexpected rollup {k} {m}")
            r["values"][m] = dict(cell, component_ids=[t["id"] for t in terms])
        if delta:
            # Adjust like-for-like. The approved cash statement uses a different expense vintage.
            for k, sign in [("net-income", 1), ("allocation-yield-kept", -1), ("non-cash", -1)]:
                shift(cf[k]["values"][m], sign * delta, ref)
        cumulative += delta
        if cumulative:
            for k in ("current_earnings", "total_equity", "liabilities_equity"):
                shift(bs[k]["values"][m], cumulative, ref)
                bs[k]["total"] = deepcopy(bs[k]["values"][m])
    for k in changed:
        rows[k]["total"] = combine([(m, 1, v) for m, v in rows[k]["values"].items()])
    resum(cf, ["net-income", "allocation-yield-kept", "non-cash"])


if __name__ == "__main__":
    stage(
        BASE,
        ["income", "cash-flow", "balance-sheet"],
        amend,
        "Spark #18 Ethereum PAU sUSDC yield and RLUSD swap results",
    )
