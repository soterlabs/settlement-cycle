"""D-284 stablecoin swaps, Pendle acquisitions and D-099 Sky-paid marketing."""

from decimal import Decimal as D

from scripts.dec_entity_control import MONTHS, run


def calculate(m, bs, cf, inc, data):
    def legs(t, k):
        return sum(
            r["amount"] * (1 if r["direction"] == "in" else -1)
            for r in data["legs"]
            if r["month"] == t and r["class"] == k
        )

    def opex(t):
        if t == "2026-11":
            # The expense source does not extend to November. Carry only the recurring
            # October budget as an estimate. Never carry the one-off bounty.
            return sum(
                inc("expenses." + line, "2026-10")
                for line in ("compensation", "external_services", "technology", "other_operating")
            )
        return inc("expenses.operating", t) - inc("expenses.marketing", t)

    def swap(t):
        return legs(t, "conversion")

    months = [t for t in MONTHS if t <= m]
    spend = sum(opex(t) - inc("expenses.operating", t) for t in months)
    purchase = legs(m, "pendle_purchase")
    treasury = reward = gain = 0
    if m == "2026-11":
        position = data["pendle"]
        treasury = sum(position[k + "_units"] * position[k + "_to_usds"] for k in ("lp", "yt"))
        token = data["reward"]
        if token["units"] != data["closing"]["units"]:
            raise ValueError("Check PENDLE disposals")
        reward = token["units"] * token["price"]
        treasury += token["units"] * data["closing"]["price"]
        gain = treasury + purchase - reward

    # D-284 attributes conversion to cash. Use the actual amount paid as
    # cost basis for the May/June buys rather than the inferred share price.
    def basis(t):
        return (
            legs(t, "pendle_purchase") - cf("investments", t) if t in {"2026-05", "2026-06"} else 0
        )

    gain += basis(m)
    # In this window the only changes to spending land in prepaid months.
    if spend and bs("assets.prepaid_expenses") < spend:
        raise ValueError("Reclassify payable")
    return {
        "asset change": treasury - spend,
        "liability change": 0,
        "equity change": sum(swap(t) + basis(t) for t in months) + reward + gain - basis(m) - spend,
        "operating change": swap(m),
        "investing change": purchase - cf("investments"),
        "operating budget": opex(m),
        "net conversion": swap(m),
        "investment cash": purchase,
        "PENDLE receipt": reward,
        "additional gain": gain,
        "income change": reward + gain + swap(m) + inc("expenses.operating") - opex(m),
    }


def details(row, m, bs, cf, inc, data, lines):
    conversion = row["net conversion"]
    reward = row["PENDLE receipt"]
    gains = row["additional gain"]
    revenue = conversion + gains + reward
    income = row["income change"]
    spend = revenue - income
    if m == "2026-10":
        inc("expenses.marketing", 0, replace=True)
    if m == "2026-11":
        for key, line in lines["income"].items():
            if key.startswith(
                (
                    "expenses.compensation",
                    "expenses.external_services",
                    "expenses.technology",
                    "expenses.other_operating",
                )
            ):
                c = line["values"]["2026-10"]
                if c["value"] is not None:
                    inc(key, D(c["value"]), replace=True, estimate=True)
        for log in data["ethereum_receipts"]:
            units = D(log["raw_units"]) / 10**18
            if log["tx"] == data["reward"]["tx"]:
                assert abs(units - data["reward"]["units"]) < D("1e-10")
            else:
                assert units == -row["investment cash"]
    for k in ("expenses.operating", "expenses.total", "statement.noninterest_expense"):
        inc(k, spend, estimate=True)
    for k in ("statement.other_income", "statement.noninterest_income", "statement.net_revenue"):
        inc(k, revenue, estimate=True)
    inc("statement.gains", gains, estimate=True)
    inc("statement.net_income", income, estimate=True)
    cf("net-income", income, estimate=True)
    cf("non-cash", -reward - gains)
    cf("expenses-booked", spend, estimate=True)
    cf("investments", row["investing change"])
    # November's second Pendle market, at its closing value: what was paid for it (the investment
    # cash, negative) plus its gain since and the PENDLE it earned. Prepaid expenses keeps only the
    # change in spending (Sheet: Pendle sUSDS positions, oa.pendle; Prepaid expenses, oa.pre).
    stock = reward + gains - row["investment cash"] if m == "2026-11" else 0
    bs("assets.treasury", stock, estimate=True)
    bs("assets.prepaid_expenses", row["asset change"] - stock, estimate=True)
    bs("assets.other", row["asset change"], estimate=True)
    for k in ("equity.current", "equity.retained_earnings"):
        bs(k, row["equity change"], estimate=True)


def other_income(report, data):
    from copy import deepcopy

    rows = report["statement_rows"]
    template = next(r for r in rows if r["id"] == "gains")
    lines = {r["id"]: r for r in report["lines"]}
    for key, label, source in (
        ("other_income.stablecoin_swaps", "Gains (losses) on stablecoin swaps", "net conversion"),
        ("revenue.other_rewards", "PENDLE rewards", "PENDLE receipt"),
    ):
        line = deepcopy(lines["statement.gains"])
        line.update(id=key, label=label)
        total = D(0)
        for m, c in line["values"].items():
            if m not in data:
                c.update(
                    value=None,
                    known_value=None,
                    status="unavailable",
                    applicability="not_applicable",
                    reason="Outside historical replay",
                    source_paths=[],
                )
                continue
            v = data[m][source]
            c.update(
                value=str(v),
                known_value=None,
                status="available",
                reason=None,
                basis=source,
                source_paths=["scripts/dec_skybase_evidence.json"],
                quality="estimate" if source == "PENDLE receipt" else "supported",
            )
            if m <= report["totals_through"][:7]:
                total += v
        line["total"].update(
            value=str(total), basis=source, source_paths=["scripts/dec_skybase_evidence.json"]
        )
        report["lines"].append(line)
        rows.insert(rows.index(template) + 1, dict(template, id=key, label=label, metric_id=key))
        lines["statement.other_income"]["components"].append(dict(id=key, sign=1))


def stage(base):
    from scripts.dec_release import entity

    entity("skybase", calculate, details, base, extra=other_income)


if __name__ == "__main__":
    from sys import argv

    if len(argv) > 1:
        stage(argv[1])
    else:
        run("skybase", calculate)
