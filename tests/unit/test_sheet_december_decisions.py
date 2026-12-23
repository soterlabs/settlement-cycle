"""The Sheet's decisions of 15 to 22 Dec 2026 (accounting-reference 505f039) in live statements."""

from decimal import Decimal as D

from settle.revenue import sheet_other_income, sky_rerun_exclusions
from settle.revenue.cash_flow.build import expense_inputs
from settle.revenue.entity.config import expenses
from settle.revenue.entity.funding_corrections import grove
from settle.revenue.financial import metric
from settle.revenue.financial_spark_review import apply_rerun_exclusion, apply_sheet_other_income
from settle.revenue.reporting_expenses import snapshot


def statement(as_of):
    periods = [
        dict(key=m, state="complete") for m in ("2026-05", "2026-06", "2026-07")
    ] + [dict(key="2026-12", state="future")]
    funding = dict(
        id="funding.sky.net",
        components=[],
        values={
            p["key"]: metric("1000000") if p["state"] != "future" else metric(reason="future_period")
            for p in periods
        },
    )
    return dict(as_of=as_of, periods=periods, lines=[funding]), funding


def test_d291_leaves_the_rerun_out_of_sparks_base_rate_from_the_sheet_of_22_december():
    report, funding = statement("2026-12-22")
    apply_rerun_exclusion(report, {"funding.sky.net": funding})
    assert {m: D(c["value"]) for m, c in funding["values"].items() if c["value"]} == {
        "2026-05": D("1000000"),
        "2026-06": D("1000000") - D("53607.89"),
        "2026-07": D("1000000") - D("43705.50"),
    }
    assert funding["components"][-1] == dict(id="funding.sky.rerun_after_settlement", sign=1)
    june = report["lines"][-1]["values"]["2026-06"]
    assert june["basis"] == "approved_D291_rerun_excluded_by_earning_month"
    assert june["source_paths"] == ["accounting-reference:D-291", sky_rerun_exclusions.policy_hash()]
    assert report["lines"][-1]["values"]["2026-12"]["status"] == "future"

    retained, funding = statement("2026-12-09")
    apply_rerun_exclusion(retained, {"funding.sky.net": funding})
    assert len(retained["lines"]) == 1 and funding["components"] == []


def test_d291_leaves_the_rerun_out_of_groves_july_base_rate():
    assert sky_rerun_exclusions.months("grove") == {"2026-07": D("-39939.59")}
    corrections = grove()
    # July had no other correction; the exclusion is the whole month's adjustment.
    assert corrections["months"]["2026-07"] == "-39939.59"
    assert "accounting-reference:D-291" in corrections["source_refs"]


def test_d283_books_groves_sky_paid_cost_in_april_external_services():
    rows = {r["id"]: r["values"] for r in expenses("grove")["lines"]}
    before = {r["id"]: r["values"] for r in expenses("grove", sky_paid=False)["lines"]}
    for key in (
        "expenses.external_services.engineering",
        "expenses.external_services",
        "expenses.operating",
        "expenses.total",
    ):
        assert D(rows[key]["2026-04"]) - D(before[key]["2026-04"]) == D("34902")
        assert rows[key]["2026-05"] == before[key]["2026-05"]
    # The Sheet's April External services (F1 L12.1).
    assert D(rows["expenses.external_services"]["2026-04"]) == D("434867")
    for revision in (expenses("grove", sky_paid=False), expenses("grove", original=True)):
        import hashlib
        import json

        ref = hashlib.sha256(
            json.dumps(revision, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        assert snapshot("grove", 2026, ref)["snapshot"] == revision


def test_d052_spk_for_liquidity_is_an_own_token_expense_in_june():
    rows = {r["id"]: r["values"] for r in snapshot("spark", 2026)["snapshot"]["lines"]}
    assert D(rows["expenses.liquidity"]["2026-06"]) == D("393819.84")
    total, cash, addback, _ = expense_inputs("2026-06")
    assert total - cash == addback
    assert addback >= D("393819.84")


def test_the_sheets_other_income_rows_by_month():
    def months(prime, row):
        return {m: str(v) for m, v in sheet_other_income.months(prime, row).items()}

    # D-259: the Sheet's Unidentified receipts (F1 L5c.2), each pinned to its transaction.
    assert months("spark", "unidentified_receipts") == {
        "2026-01": "33129.32", "2026-03": "0.02", "2026-04": "0.01", "2026-05": "0.01", "2026-07": "10750.00", "2026-09": "8502.75", "2026-11": "90050.0",
    }
    assert months("grove", "unidentified_receipts") == {
        "2026-03": "105.47", "2026-04": "5768.94", "2026-06": "9259.28", "2026-07": "6500.0",
    }
    # D-284: Gains (losses) on stablecoin swaps (F1 L5b).
    assert months("spark", "stablecoin_swaps")["2026-07"] == "52051.80"
    assert months("spark", "stablecoin_swaps")["2026-04"] == "-1366.00"
    # D-028 and D-308: Other interest income (F1 L5c.1) without Steakhouse and SKY staking.
    interest = months("spark", "other_interest")
    assert (interest["2026-01"], interest["2026-07"], interest["2026-11"]) == ("8941.39", "764.32", "839.01")
    assert months("grove", "other_interest") == {}


def income_statement(as_of):
    periods = [dict(key="2026-07", state="complete"), dict(key="2026-12", state="future")]

    def line(line_id, value, components=()):
        values = {"2026-07": metric(value), "2026-12": {**metric(reason="future_period"), "status": "future"}}
        return dict(id=line_id, components=[dict(id=c, sign=1) for c in components], values=values)

    return dict(as_of=as_of, periods=periods, lines=[
        line("revaluation.ops_reserves", "1000"),
        line("gains.other_reserves", "1000", ["revaluation.ops_reserves"]),
        line("revaluation.eth", "5"),
        line("gains.eth_weth", "5", ["revaluation.eth"]),
    ])


def test_spark_takes_the_sheets_other_income_from_the_sheet_of_22_december():
    report = income_statement("2026-12-22")
    apply_sheet_other_income(report)
    rows = {r["id"]: r for r in report["lines"]}
    july = {k: rows[k]["values"]["2026-07"] for k in (
        "other_income.unidentified_receipts", "other_income.stablecoin_swaps", "other_income.other_interest")}
    assert {k: D(c["value"]) for k, c in july.items()} == {
        "other_income.unidentified_receipts": D("10750"),
        "other_income.stablecoin_swaps": D("52051.80"),
        "other_income.other_interest": D("764.32"),
    }
    assert july["other_income.unidentified_receipts"]["recognition"] == "receipt"
    assert july["other_income.unidentified_receipts"]["source_paths"] == [
        "accounting-reference:D-259", sheet_other_income.policy_hash()]
    # Non-interest income takes them through the rollup.
    assert all(rows[k].get("unallocated_fee_income") for k in july)
    # D-308: the interest on swept fee tokens leaves the reserve gains for Other interest income.
    assert D(rows["revaluation.ops_reserves_interest"]["values"]["2026-07"]["value"]) == D("-112.13")
    assert D(rows["gains.other_reserves"]["values"]["2026-07"]["value"]) == D("1000") - D("112.13")
    assert D(rows["gains.eth_weth"]["values"]["2026-07"]["value"]) == D("5")
    assert rows["other_income.other_interest"]["values"]["2026-12"]["status"] == "future"

    retained = income_statement("2026-12-09")
    apply_sheet_other_income(retained)
    assert [r["id"] for r in retained["lines"]] == [r["id"] for r in income_statement("")["lines"]]


def test_grove_books_the_sheets_unidentified_receipts_in_the_month_received():
    from datetime import date

    from settle.revenue.entity.native_income import unidentified_receipts
    from settle.revenue.entity.project import known

    noninterest = dict(id="statement.noninterest_income", metric=known("100"), components=[])
    rows = [noninterest]
    unidentified_receipts(rows, date(2026, 7, 31), {"prime": "grove"})
    receipts = rows[-1]
    assert receipts["id"] == "other_income.unidentified_receipts"
    assert D(receipts["metric"]["value"]) == D("6500")
    assert receipts["metric"]["basis"] == "approved_sheet_other_income_by_month"
    assert D(noninterest["metric"]["value"]) == D("6600")

    rows = [dict(id="statement.noninterest_income", metric=known("100"))]
    unidentified_receipts(rows, date(2026, 5, 31), {"prime": "grove"})
    assert D(rows[-1]["metric"]["value"]) == 0
    assert D(rows[0]["metric"]["value"]) == D("100")


def test_the_sheets_spark_allocations_by_month():
    from settle.revenue import sheet_allocations as sheet

    income = {key: {m: str(v) for m, v in sheet.months(spec).items()} for key, spec in sheet.income().items()}
    # D-056: the sUSDC the Ethereum ALM Proxy holds earns Allocation revenue (F1 L7 sUSDC).
    assert income["susdc"] == {"2026-10": "153236.93", "2026-11": "125127.34"}
    # D-047: Spark Blue Chip USDC on XLayer from November.
    assert income["xlayer_morpho"] == {"2026-11": "6389.04"}
    # D-063: the fees the settlement did not charge, from 26 May (the Sheet's F1 L7 S62).
    assert income["uniswap_usdt_usds"]["2026-06"] == "5044.55"
    assert income["uniswap_usdt_usds"]["2026-11"] == "-865.87"
    balance = {key: {m: str(v) for m, v in sheet.months(spec).items()} for key, spec in sheet.balance().items()}
    assert balance["xlayer_morpho"] == {"2026-11": "49228306.79"}
    assert balance["usdg"]["2026-07"] == "50.04" and balance["usdg"]["2026-11"] == "3936.78"
    assert balance["sdai"] == {"2026-02": "446.93"}


def test_spark_takes_the_sheets_allocation_revenue_from_the_sheet_of_22_december():
    from settle.revenue import sheet_allocations as sheet
    from settle.revenue.financial_spark_review import apply_sheet_allocations, sheet_allocation_rows

    periods = [dict(key="2026-11", state="complete"), dict(key="2026-12", state="future")]
    report = dict(as_of="2026-12-22", periods=periods, lines=[])
    apply_sheet_allocations(report)
    rows = {r["id"]: r for r in report["lines"]}
    susdc = rows["investment.susdc"]
    assert susdc["family"] == "Other reviewed vaults"
    assert D(susdc["values"]["2026-11"]["value"]) == D("125127.34")
    assert susdc["values"]["2026-11"]["source_paths"] == ["accounting-reference:D-056", sheet.policy_hash()]
    assert susdc["values"]["2026-12"]["status"] == "future"
    assert rows["investment.morpho.xlayer_blue_chip_usdc"]["family"] == "Morpho vaults"
    assert rows["investment.amm.uniswap_v4.usdt_usds_uncharged"]["family"] == "Uniswap v4"

    def row(id, parent, depth, metric_id=None):
        return dict(id=id, parent=parent, depth=depth, kind=None, metric_id=metric_id or id)

    layout = [
        row("interest", None, 1, "statement.interest"),
        row("statement.family.morpho_vaults", "interest", 2),
        row("investment.morpho.blue_chip_usdc", "statement.family.morpho_vaults", 3),
        row("statement.family.uniswap_v4", "interest", 2),
        row("investment.amm.uniswap_v4.usdt_usds", "statement.family.uniswap_v4", 3),
        row("investment.amm.uniswap_v4.rlusd_usds", "statement.family.uniswap_v4", 3),
        row("investment.susds", "interest", 2),
        row("investment.susds.transit", "investment.susds", 3),
        row("rewards", None, 1),
    ]
    sheet_allocation_rows(report, layout)
    order = [(r["id"], r["parent"]) for r in layout]
    assert order.index(("investment.morpho.xlayer_blue_chip_usdc", "statement.family.morpho_vaults")) == 3
    assert order.index(("investment.amm.uniswap_v4.usdt_usds_uncharged", "statement.family.uniswap_v4")) == 6
    assert order.index(("investment.susdc", "interest")) == 10

    retained = dict(as_of="2026-12-09", periods=periods, lines=[])
    apply_sheet_allocations(retained)
    assert retained["lines"] == []


def test_spark_balance_sheet_takes_the_uncollected_uniswap_fees_from_the_stored_closing():
    from settle.revenue.balance_sheet import sheet_stock, stock, uniswap_fees
    from settle.revenue import sheet_allocations as sheet

    cell = stock("9964152.95", ref="stocks:a")
    document = {"ownership": {"S62": {"excluded_sky_fees": "1060.31"}}}
    moved = uniswap_fees(cell, document)
    assert D(moved["value"]) == D("9965213.26")  # the Sheet's 30 Sep 2026 USDT / USDS
    assert moved["source_refs"] == ["stocks:a"] and cell["value"] == "9964152.95"
    assert uniswap_fees(cell, {"ownership": {}}) is cell
    usdg = sheet_stock(sheet.balance()["usdg"], D("50.04"), "stocks:b")
    assert usdg["source_refs"] == ["stocks:b"] and usdg["recognition"] == "closing_balance"
    assert usdg["basis"] == sheet.BASIS
    assert sheet_stock(sheet.balance()["usdg"], D("1"), None)["value"] is None


def test_months_after_the_sheets_november_are_unknown_not_nil():
    from datetime import date

    from settle.revenue import sheet_allocations as sheet
    from settle.revenue.balance_sheet import sheet_stock
    from settle.revenue.entity.native_income import unidentified_receipts
    from settle.revenue.entity.project import known
    from settle.revenue.financial_spark_review import apply_sheet_allocations

    assert sheet.through() == sheet_other_income.through() == "2026-11"
    periods = [dict(key="2026-11", state="complete"), dict(key="2026-12", state="partial")]
    report = dict(as_of="2026-12-22", periods=periods, lines=[])
    apply_sheet_allocations(report)
    december = report["lines"][0]["values"]["2026-12"]
    assert december["status"] == "unavailable" and december["reason"] == sheet.BEYOND
    assert sheet_stock(sheet.balance()["usdg"], None, "stocks:a")["status"] == "unavailable"
    rows = [dict(id="statement.noninterest_income", metric=known("100"))]
    unidentified_receipts(rows, date(2026, 12, 31), {"prime": "grove"})
    assert rows[-1]["metric"]["status"] == "unavailable"
    assert rows[0]["metric"]["status"] == "partial"
