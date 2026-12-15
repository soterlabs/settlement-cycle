"""Original instructions constrain estimates, not monthly statement outputs."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.revenue.entity.build import cash_rows, row
from settle.revenue.entity.grove_penalty import expenses, sources, split
from settle.revenue.entity.project import known, validate_metric
from tests.unit.test_entity_reporting import config, evidence, find


def test_signed_trueup_split_keeps_loss_month_credits_and_conserves_instruction():
    result = split(D("30"), {"2026-01": D(-20), "2026-02": D(120)})
    assert result == {"2026-01": D(-6), "2026-02": D(36)}
    assert sum(result.values()) == 30
    with pytest.raises(ValueError, match="Invalid"):
        split(D(30), {"2026-01": D(-1)})


def test_primary_post_controls_are_not_charged_again_in_payment_month():
    source = sources()
    values = {m: D(v) for m, v in source["months"].items()}
    # Original source instructions: two direct penalties, retrospective charge,
    # June credit and 30% of January/February's original settled income.
    assert sum(values.values()) == D("1494212") + D(".3") * (D(6090) + D(5630)) - D(".40")
    assert values["2026-02"] == D("866811.69")
    assert values["2026-06"] < 0
    assert "2026-07" not in values
    assert source["limitation"]


def test_expense_and_indirect_cash_flow_keep_withholding_noncash():
    c = config()
    c["launch_penalties"] = dict(
        months={"2026-01": "7"}, input_hash="source", source_refs=[], basis="test"
    )
    rows = [
        row(k, k, known(v))
        for k, v in [
            ("expenses.operating", "10"),
            ("expenses.incentives", "0"),
            ("expenses.distribution", "0"),
            ("expenses.other", "0"),
        ]
    ]
    result = expenses(rows, date(2026, 1, 31), c)
    assert find(result, "expenses.other")["value"] == "7"
    assert find(result, "expenses.total")["value"] == "17"
    assert find(rows, "expenses.other")["value"] == "0"
    for r in result:
        validate_metric(r["metric"])
    income = result + [
        row(k, k, known(v))
        for k, v in [
            ("statement.net_income", "83"),
            ("statement.net_revenue", "100"),
            ("statement.noninterest_expense", "17"),
        ]
    ]
    cash, events, _ = cash_rows(evidence(c), income, c, {"records": []})
    assert find(cash, "expenses-paid")["value"] == "0"
    assert find(cash, "net-operating")["value"] == "0"
    assert not events
    mtd = expenses(rows, date(2026, 1, 15), c)
    assert find(mtd, "expenses.launch_penalty")["value"] is None
