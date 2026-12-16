"""Restage the financial statements on #391 with reviewed USDT yield and Base rewards."""

from copy import deepcopy
from decimal import Decimal as D

from scripts.stage_spark_autumn_yield import shift
from scripts.stage_spark_partner import resum, stage
from settle.revenue.cash_flow.model import amount
from settle.revenue.spark_morpho_review import FILE, REWARD, base_changes, proof, vault_income
from settle.revenue.statement_rollups import combine
from settle.revenue.verification import digest

BASE = "8bac011357eb075dcf50f726baa0efab51a78c5fe11e6facc8637434563bc9ab"
FAMILY = "statement.family.morpho_vaults"
CASH = ["net-income", "allocation-yield-kept", "non-stable-gains", "non-cash"]


def amend(income, cash, balance):
    rows, cf, bs = ({r["id"]: r for r in doc["lines"]} for doc in (income, cash, balance))
    if REWARD in rows:
        raise ValueError("Reward already applied")
    ref = digest(proof())
    reward = dict(
        id=REWARD,
        label="Base MORPHO rewards",
        family="Morpho vaults",
        aggregation="leaf",
        values={},
    )
    rows[REWARD] = reward
    income["lines"].append(reward)
    layout = income["statement_rows"]
    pos = next(i for i, r in enumerate(layout) if r["id"] == FAMILY)
    layout.insert(
        pos + 1,
        dict(id=REWARD, metric_id=REWARD, label=reward["label"], parent=FAMILY, depth=3, kind=None),
    )
    for k in [FAMILY, "statement.interest"]:
        rows[k]["components"].append(dict(id=REWARD, sign=1))
    touched = {REWARD}
    cumulative = D(0)
    for period in income["periods"]:
        m = period["key"]

        def cell(key, m=m):
            return rows[key]["values"][m]

        def roll(key, m=m, cell=cell):
            terms = rows[key]["components"]
            new = combine([(t["id"], t["sign"], cell(t["id"])) for t in terms])
            if "component_ids" in cell(key):
                new["component_ids"] = [t["id"] for t in terms]
            rows[key]["values"][m] = new
            touched.add(key)

        earned, gain, stock = base_changes(m)
        anchor = cell("investment.venue.rlusd_conversion")
        reward["values"][m] = dict(
            anchor,
            basis="Base Merkl MORPHO at receipt" if earned else "Outside reviewed claim",
            source_paths=[FILE, ref],
            value=str(earned) if anchor["value"] is not None else None,
            known_value=None if anchor["value"] is not None else str(earned),
        )
        for venue, ev in proof()["vaults"].get(m, {}).items():
            raw = "audit.net_supply." + venue
            value = vault_income(
                ev,
                cell("fees.curator." + venue)["value"],
                cell("audit.self_curation." + venue)["value"],
            )
            cell(raw).update(
                value=str(value),
                basis="Closing claim less opening, net deposits and gross curation",
                quality="supported",
                source_paths=[FILE, ref],
            )
            touched.add(raw)
            roll("investment.venue." + venue)
        if m in proof()["vaults"]:
            roll("investment.morpho.blue_chip_usdt")
        before = amount(cell("statement.interest"))
        roll(FAMILY)
        roll("statement.interest")
        allocation = amount(cell("statement.interest")) - before
        if gain:
            shift(cell("gains.morpho"), gain, ref)
            touched.add("gains.morpho")
            roll("statement.gains")
            roll("statement.noninterest_income")
        delta = allocation + gain
        if not delta and not cumulative:
            continue
        roll("statement.net_interest")
        roll("statement.net_revenue")
        # Carry the incremental result across retained vintages without replacing unrelated partial inputs.
        shift(cell("statement.net_income"), delta, ref)
        touched.add("statement.net_income")
        for key, change in zip(CASH, [delta, -allocation, -gain, -delta], strict=True):
            if change:
                shift(cf[key]["values"][m], change, ref)
        cumulative += delta
        for key, change in [
            ("current_earnings", cumulative),
            ("total_equity", cumulative),
            ("liabilities_equity", cumulative),
            ("nonstable", stock),
            ("total_assets", stock),
        ]:
            if change:
                shift(bs[key]["values"][m], change, ref)
                bs[key]["total"] = deepcopy(bs[key]["values"][m])
    for key in touched:
        rows[key]["total"] = combine([(m, 1, v) for m, v in rows[key]["values"].items()])
    resum(cf, CASH)


if __name__ == "__main__":
    stage(
        BASE,
        ["income", "cash-flow", "balance-sheet"],
        amend,
        "Spark #18 USDT vault capital flows and Base Merkl reward inventory",
    )
