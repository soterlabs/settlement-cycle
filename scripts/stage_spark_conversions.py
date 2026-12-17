"""Restage Spark ALM exchanges on the reviewed vault release."""

from copy import deepcopy
from decimal import Decimal as D

from scripts.stage_spark_autumn_yield import shift
from scripts.stage_spark_partner import resum, stage
from settle.revenue.cash_flow.model import amount
from settle.revenue.spark_conversions import METRIC, monthly, proof
from settle.revenue.statement_rollups import combine
from settle.revenue.verification import digest

BASE = "68b299543d9b9c5535c689835de93fe7d2abb6e1edcaf46b8904de205a202f7b"
FAMILY = "statement.family.pyusd"
CASH = ["net-income", "allocation-yield-kept", "non-cash"]
ETH = "investment.susds.ethereum"
ANCHOR = "investment.venue.rlusd_conversion"


def amend(income, cash, balance):
    rows, cf, bs = ({r["id"]: r for r in doc["lines"]} for doc in (income, cash, balance))
    if METRIC in rows or FAMILY in rows:
        raise ValueError("Check existing PYUSD results")
    ref = digest(proof())
    term = dict(id=METRIC, sign=1)
    for row in [
        dict(id=METRIC, label="PYUSD conversion result", aggregation="leaf"),
        dict(id=FAMILY, label="PYUSD revenue", aggregation="subtotal", components=[term]),
    ]:
        row.update(family="PYUSD", values={})
        rows[row["id"]] = row
        income["lines"].append(row)
    rows["statement.interest"]["components"].append(term)
    layout = income["statement_rows"]
    pos = next(i for i, r in enumerate(layout) if r["id"] == ANCHOR)
    layout.insert(
        pos + 1, dict(layout[pos], id=METRIC, metric_id=METRIC, label=rows[METRIC]["label"])
    )
    touched = {METRIC}
    cumulative = D(0)
    for period in income["periods"]:
        m = period["key"]
        cutoff = period["actual_cutoff"]

        def cell(key, m=m):
            return rows[key]["values"][m]

        def roll(key, m=m, cell=cell):
            terms = rows[key]["components"]
            new = combine([(t["id"], t["sign"], cell(t["id"])) for t in terms])
            if "component_ids" in rows[key]["values"].get(m, {}):
                new["component_ids"] = [t["id"] for t in terms]
            rows[key]["values"][m] = new
            touched.add(key)

        raw = monthly(cutoff)
        anchor = cell(ANCHOR)
        if raw:
            raw.pop("kind")
        rows[METRIC]["values"][m] = dict(
            anchor,
            **(
                raw
                or dict(
                    basis="No matched PYUSD exchange in reviewed window",
                    source_paths=[ref],
                    value="0" if anchor["value"] is not None else None,
                    known_value=None if anchor["value"] is not None else "0",
                )
            ),
        )
        roll(FAMILY)
        susds = monthly(cutoff, "sUSDS")
        if susds:
            shift(cell(ETH), D(susds["value"]), ref)
            cell(ETH)["source_paths"].extend(susds["source_paths"])
            touched.add(ETH)
            roll("investment.susds")
            roll("statement.family.susds")
        before = amount(cell("statement.interest"))
        roll("statement.interest")
        delta = amount(cell("statement.interest")) - before
        if delta != sum(D(r["value"]) for r in (raw, susds) if r):
            raise ValueError(f"Unexpected allocation delta {m}")
        if delta:
            roll("statement.net_interest")
            roll("statement.net_revenue")
            shift(cell("statement.net_income"), delta, ref)
            touched.add("statement.net_income")
            for key, change in zip(CASH, [delta, -delta, -delta], strict=True):
                shift(cf[key]["values"][m], change, ref)
        cumulative += delta
        for key in ["current_earnings", "total_equity", "liabilities_equity"]:
            shift(bs[key]["values"][m], cumulative, ref)
            bs[key]["total"] = deepcopy(bs[key]["values"][m])
    for key in touched:
        rows[key]["total"] = combine([(m, 1, v) for m, v in rows[key]["values"].items()])
    resum(cf, CASH)


if __name__ == "__main__":
    stage(
        BASE,
        ["income", "cash-flow", "balance-sheet"],
        amend,
        "Spark #18 matched Curve and Uniswap execution results at reporting par",
    )
