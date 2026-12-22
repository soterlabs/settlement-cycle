"""The Sheet's decisions of 15 to 22 Dec 2026 (accounting-reference 505f039) in live statements."""

from decimal import Decimal as D

from settle.revenue import sky_rerun_exclusions
from settle.revenue.cash_flow.build import expense_inputs
from settle.revenue.entity.config import expenses
from settle.revenue.entity.funding_corrections import grove
from settle.revenue.financial import metric
from settle.revenue.financial_spark_review import apply_rerun_exclusion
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
