"""D-168 outside payments, D-215 prepaid roll, D-122 share NAV and D-277 cash swaps."""

from scripts.dec_entity_control import MONTHS, run


def calculate(m, bs, cf, inc, data):
    prior = sum(r["amount"] for r in data["prior"])
    if len({(r["tx"], r["li"]) for r in data["prior"]}) != len(data["prior"]):
        raise ValueError("Duplicate funding")
    legs = data["legs"]

    for r in legs:
        if r["month"] == "2026-11" and r["class"] in {"paid_to_outside", "cash_to_cash"}:
            (log,) = [
                e for e in data["ethereum_receipts"] if (e["tx"], e["index"]) == (r["tx"], r["li"])
            ]
            if abs(r["amount"]) * 10 ** (6 if r["token"] in ("USDC", "USDT") else 18) != int(
                log["raw_units"]
            ):
                raise ValueError("Mismatch with Ethereum transfer log")

    def flow(t, kind):
        return sum(r["amount"] for r in legs if r["month"] == t and r["class"] == kind)

    def nav(t):
        if t == "2026-09":
            return bs("assets.allocations", t)
        return sum(r["convertToAssets"] for r in data["positions"][t])

    def monthly(t):
        previous = MONTHS[MONTHS.index(t) - 1]
        principal = sum(data["flows"][t].values())
        return (
            nav(t)
            - nav(previous)
            - principal
            + flow(t, "cash_to_cash")
            - inc("statement.investment_income", t)
        )

    asset = liability = equity = operating = investing = prepaid = expense = swap = 0
    retained = bs("equity.retained") - prior
    if m in data["positions"]:
        (due,) = [s for s in data["spells"] if s["months"] == [m]]
        if flow(m, "from_sky_settlement") != cf("sky-demand-receipts"):
            raise ValueError("Unexpected spell")
        # Carry September's accrued operating expenses separately from the Sky mint.
        opening = bs("liabilities.payables", "2026-09") - data["spells"][0]["mint"]
        months = sorted(t for t in data["positions"] if t <= m)
        accrued = opening + sum(
            inc("expenses.operating", t) + flow(t, "paid_to_outside") for t in months
        )
        prepaid = max(0, -accrued)
        asset = (
            nav(m)
            - bs("assets.allocations")
            + due["send"]
            - bs("assets.receivables")
            + prepaid
            - bs("assets.other")
        )
        liability = due["mint"] + max(0, accrued) - bs("liabilities.payables")
        # November retained earnings in the snapshot do not roll from October.
        retained = (
            bs("equity.retained", "2026-09")
            - prior
            + sum(inc("statement.net_income", t) + monthly(t) for t in months)
        )
        equity = prior + retained - bs("equity.retained")
        swap = flow(m, "cash_to_cash")
        expense = flow(m, "paid_to_outside")
        # Move the venue receipts out of operating and include them in net principal once.
        investing = -sum(data["flows"][m].values()) - cf("allocation-changes")
        operating = expense - cf("expenses-paid") + swap - cf("external-receipts")
    return {
        "asset change": asset,
        "liability change": liability,
        "equity change": equity,
        "operating change": operating,
        "investing change": investing,
        "prior capital reclassified": prior,
        "retained": retained,
        "prepaid": prepaid,
        "operating payments reviewed": expense if m in data["positions"] else None,
        "conversion": swap,
        "income change": monthly(m) if m in data["positions"] else 0,
    }


PREPAID = "reference.balance.oa.pre"


def prepare(docs):
    """Prepaid expenses, the first row under Other assets, as on the Sheet (D-215, ``oa.pre``).

    Other assets has no row for it, so the November prepayment would otherwise sit in "Other".
    """
    from copy import deepcopy

    bs = docs["balance-sheet"]
    lines = {line["id"]: line for line in bs["lines"]}
    if PREPAID in lines:
        raise ValueError("Osero already has a Prepaid expenses row")
    other = lines["reference.balance.oa.other"]
    row = deepcopy(other)
    row.update(id=PREPAID, label="Prepaid expenses", reference_id="oa.pre")
    bs["lines"].insert(bs["lines"].index(other), row)
    for cell in lines["assets.other"]["values"].values():
        missing = cell.get("missing_components")
        if missing and "reference.balance.oa.other" in missing:
            missing.insert(missing.index("reference.balance.oa.other"), PREPAID)


def details(row, m, bs, cf, inc, data, lines):
    prior = row["prior capital reclassified"]
    bs("equity.capital", prior, estimate=True)
    # Contributed capital > Other contributions, as on the Sheet (cc.oth, D-048).
    bs("equity.offchain", prior, replace=True, estimate=True)
    bs("equity.retained", row["retained"], replace=True, estimate=True)
    if m not in data["positions"]:
        return
    (due,) = [s for s in data["spells"] if s["months"] == [m]]
    for k in ("assets.receivables", "reference.balance.ar.sky"):
        bs(k, due["send"], replace=True)
    bs("liabilities.payables", row["liability change"], replace=True, estimate=True)
    bs("reference.balance.ap.sky", due["mint"], replace=True)
    bs(
        "reference.balance.ap.exp",
        row["liability change"] - due["mint"],
        replace=True,
        estimate=True,
    )
    if row["prepaid"]:
        for k in ("assets.other", PREPAID):
            bs(k, row["prepaid"], replace=True, estimate=True)
        # The prepayment is all Osero holds in Other assets this month.
        bs("reference.balance.oa.other", 0, replace=True)
        lines["balance-sheet"]["assets.other"]["values"][m]["missing_components"] = []
    delta = row["income change"]
    if m == "2026-10":
        opening = lines["balance-sheet"]["assets.allocations"]["values"]["2026-09"]
        from decimal import Decimal

        inc(
            "investment.sparklend.usds",
            -Decimal(opening["value"] or opening["known_value"]) - data["flows"][m]["O1"],
            replace=True,
        )
    swap = row["conversion"]

    def nav(t, symbol):
        return sum(
            r["convertToAssets"] for r in data["positions"].get(t, []) if r["symbol"] == symbol
        )

    for k, symbol, venue in [
        ("investment.gauntlet.usdc", "ogusdcp", "O3"),
        ("investment.gauntlet.base.usdc", "ogUSDCb", "O4"),
    ]:
        close = nav(m, symbol)
        if not close:
            continue
        bs("assets.venue." + venue, close, replace=True)
        inc(
            k,
            close - nav(MONTHS[MONTHS.index(m) - 1], symbol) - data["flows"][m][venue],
            replace=True,
        )
    bs("assets.allocations", sum(r["convertToAssets"] for r in data["positions"][m]), replace=True)
    for k in (
        "statement.investment_income",
        "statement.net_interest_income",
        "statement.net_operating_revenue",
    ):
        inc(k, delta - swap)
    if swap:
        inc("other_income.stablecoin_swaps", swap, replace=True)
        for t, cell in lines["income"]["other_income.stablecoin_swaps"]["values"].items():
            if t != m:
                cell.update(
                    applicability="not_applicable", reason="Outside November cash conversion"
                )
        inc("statement.other_income", swap)
        for k in ("statement.other_income", "statement.net_revenue"):
            lines["income"][k]["components"].append(
                dict(id="other_income.stablecoin_swaps", sign=1)
            )
        line = lines["income"]["other_income.stablecoin_swaps"]
        line["total"] = line["values"][m].copy()
    for k in ("statement.net_revenue", "statement.net_income"):
        inc(k, delta)
    cf("net-income", delta)
    cf("non-cash", swap - delta)
    cf("expenses-paid", row["operating payments reviewed"], replace=True, estimate=True)
    cf("external-receipts", 0, replace=True)
    cf("allocation-changes", row["investing change"])


def stage(base):
    from scripts.dec_release import entity

    entity("osero", calculate, details, base, prepare=prepare)


if __name__ == "__main__":
    from sys import argv

    if len(argv) > 1:
        stage(argv[1])
    else:
        run("osero", calculate)
