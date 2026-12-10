"""Reaggregate native funding journals; do not copy financial statement costs."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.revenue.entity.funding_corrections import daily_adjustments
from settle.revenue.entity.native_income import apply
from settle.revenue.entity.project import known


def test_daily_old_new_cost_changes_belong_to_original_month_and_use_gross_credit():
    source = dict(
        already_paid="99",  # cash settlement status cannot change earned cost
        daily=[
            dict(date="2026-01-03", old_charge="10", corrected_charge="8", credit_to_grove="2"),
            dict(date="2026-01-04", old_charge="20", corrected_charge="17", credit_to_grove="3"),
            dict(date="2026-02-01", old_charge="5", corrected_charge="6", credit_to_grove="-1"),
        ],
    )
    assert daily_adjustments([source]) == {"2026-01": D(-5), "2026-02": D(1)}
    source["daily"][0]["credit_to_grove"] = "999"
    with pytest.raises(ValueError, match="inconsistent"):
        daily_adjustments([source])


def test_funding_adjustment_updates_cost_and_signed_income_once(monkeypatch):
    from settle.revenue.entity import grove_demand

    monkeypatch.setattr(grove_demand, "apply", lambda rows, *a: rows)
    config = dict(
        prime="grove",
        revision="test",
        cash_venue_ids=[],
        noncash_venues=[],
        venues=[dict(id="X", label="Vault", pricing_category="B")],
        monthly_income={
            "2026-01": dict(
                cutoff="2026-01-31", revision_id="bill", metrics={"funding.sky.net": known("80")}
            )
        },
        funding_scope=["sky"],
        funding_corrections=dict(months={"2026-01": "23"}, input_hash="journal", source_refs=[]),
    )
    native = dict(
        prime="grove",
        cutoff="2026-01-31",
        configuration_revision="test",
        positions={"X": dict(income=known("100"))},
    )
    rows = [
        dict(id=k, label=k, metric=known(v))
        for k, v in [
            ("funding.sky.net", "999"),
            ("statement.noninterest_income", "5"),
            ("statement.noninterest_expense", "0"),
        ]
    ]
    result = apply(rows, native, date(2026, 1, 31), config)
    values = {r["id"]: r["metric"]["value"] for r in result}
    assert values["funding.sky.net"] == "103"
    assert values["statement.funding"] == "103"
    assert values["statement.net_income"] == "2"
    assert "unclassified.other_funding" not in values
