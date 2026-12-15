import json
from decimal import Decimal as D

import pytest

from scripts.stage_autumn_income import DATA, L, amend, approved, grove_inputs
from settle.revenue.cash_flow.model import amount
from settle.revenue.reporting_expenses import monthly, snapshot

BASE = "89e0f50040d58e8f316446007c665c97c814c0023611995ad7e3cb13ad2a0609"
NOV = "2026-11"


def read(prime, view="income"):
    manifest = approved.release_manifest(approved.ROOT, BASE)
    meta = next(m for m in manifest["statements"] if m["prime"] == prime and m["view"] == view)
    return approved.validate_statement(
        (approved.ROOT / "statements" / (meta["revision"] + ".json")).read_bytes(), meta
    )


def test_grove_settlement_share_and_receipts():
    data = json.loads(DATA.read_text())
    current = data[NOV]
    values = grove_inputs(data["2026-10"], current)
    assert values[L + "E9"] == values[L + "E10"] == 0
    assert values[L + "E20"] == D("1108001.50")
    assert values["investment.offchain.warehouse"] == D("2130725.58")
    assert values[L + "E14"] + values["rewards.issuer.agora"] == D("346752.07")
    assert values["funding.savings"] == 0
    current["msc"]["E20"] = current["msc"]["E10"]
    with pytest.raises(ValueError, match="split"):
        grove_inputs(data["2026-10"], current)


@pytest.mark.parametrize(
    ("prime", "operating", "incentives"),
    [("grove", "876927.70", "0"), ("osero", "163769", "0"), ("spark", "2384071.04", "334983.59")],
)
def test_reporting_expenses_and_cash(prime, operating, incentives):
    income = read(prime)
    source = snapshot(prime, 2026)
    assert snapshot(prime, 2026, source["revision_id"]) == source
    amend(income, "income")
    if prime == "spark":
        original = snapshot(
            prime, 2026, "4f5bacb6569564d20246b7a2d71243b4c3600e8a19a380b279ed503727e39cb1"
        )
        assert original["snapshot"]["operating_basis"][NOV] is None
        cells = monthly(income, income["periods"][10], income["shared_expense_input"])
    else:
        cells = {line["id"]: line["values"][NOV] for line in income["lines"]}
        assert income["totals_through"] == "2026-11-30"
        cash = read(prime, "cash-flow")
        rows = {line["id"]: line["values"] for line in cash["lines"]}
        before = amount(rows["net-cash-change"][NOV])
        amend(cash, "cash-flow", income)
        assert amount(rows["net-income"][NOV]) == amount(cells["statement.net_income"])
        assert abs(amount(rows["net-cash-change"][NOV]) - before) < D(".000001")
        if prime == "grove":
            october = {row["id"]: row["values"]["2026-10"] for row in income["lines"]}
            assert amount(october["expenses.operating"]) == D("886965.86")
            assert amount(october["statement.net_income"]).quantize(D(".01")) == D("-158930.81")
            retired = next(
                row for row in income["lines"] if row["id"] == "investment.reviewed_income"
            )
            assert retired["total"]["status"] == "unavailable"
            assert amount(retired["total"]) is None
            assert cells["statement.investment_income"]["status"] == "available"
            assert amount(cells["statement.investment_income"]).quantize(D(".01")) == D(
                "6533704.77"
            )
            assert amount(cells["statement.net_interest_income"]).quantize(D(".01")) == D(
                "1945257.90"
            )
    assert amount(cells["expenses.operating"]) == D(operating)
    assert amount(cells["expenses.incentives"]) == D(incentives)
    assert cells["expenses.total"]["quality"] == "estimate"


def test_spark_market_margin_and_savings_exclusion():
    from settle.revenue.spk_margin import margin_statement

    income = read("spark")
    amend(income, "income")
    source = income["shared_expense_input"]
    management = margin_statement(income, source)
    for i, expected in enumerate(["515618.63", "527732.88", "349932.33"], 8):
        period = income["periods"][i]
        cells = monthly(management, period, source)
        assert amount(cells["expenses.compensation.spk"]) == D(expected)
    assert amount(monthly(income, income["periods"][10], source)["expenses.compensation.spk"]) == D(
        "1575789.04"
    )
    lines = {row["id"]: row for row in income["lines"]}
    assert lines["fees.sparklend.nonstable"]["values"]["2026-10"]["status"] == "available"
    assert lines["statement.net_revenue"]["values"]["2026-10"]["status"] == "available"
    assert lines["statement.net_income"]["values"]["2026-10"]["status"] == "partial"


def test_exclusion_only_applies_to_reviewed_savings_at_ops():
    from types import SimpleNamespace

    from settle.revenue.spark_treasury import ETH_ALM, OPS, OPS_SAVINGS, uncovered_fees

    token = next(iter(OPS_SAVINGS))

    def event(address, recipient):
        return SimpleNamespace(
            address=address, topic2=recipient, data="0x1", block_number=1, log_index=2
        )

    unknown, excluded = uncovered_fees(
        [event(token, OPS), event(token, ETH_ALM), event("unreviewed", OPS)], set()
    )
    assert unknown == sorted([token, "unreviewed"])
    assert len(excluded) == 1
