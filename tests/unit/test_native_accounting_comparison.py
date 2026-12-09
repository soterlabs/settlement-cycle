"""External controls stay read-only and cannot execute their formula strings."""

import importlib
from decimal import Decimal
from pathlib import Path

import pytest


def module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("compare_native_accounting_json")


def source():
    return {
        "income_statement": {
            "rows": [
                dict(id="r", label="Revenue", values={"2026-01": 10}),
                dict(id="e", label="Expense", values={"2026-01": 3}),
                dict(id="ni", label="Net income", formula="expr:{r}-{e}"),
            ]
        },
        "cash_flow": {"rows": [dict(id="cash-ni", label="Net income", formula="xtab:ni")]},
        "balance_sheet": {"rows": []},
    }


def test_offline_control_arithmetic_and_cross_statement_link(monkeypatch):
    result = module(monkeypatch).controls(source())
    assert next(r for r in result if r["id"] == "ni")["expected"] == Decimal(7)
    assert next(r for r in result if r["id"] == "cash-ni")["expected"] == Decimal(7)


def test_missing_control_is_never_an_inferred_zero(monkeypatch):
    inputs = source()
    inputs["income_statement"]["rows"][1]["values"]["2026-01"] = None
    result = module(monkeypatch).controls(inputs)
    assert {r["id"] for r in result} == {"r"}


@pytest.mark.parametrize("formula", ["expr:__import__('os')", "expr:{ni}"])
def test_invalid_or_recursive_external_expression_is_rejected(monkeypatch, formula):
    inputs = source()
    inputs["income_statement"]["rows"][2]["formula"] = formula
    with pytest.raises(ValueError):
        module(monkeypatch).controls(inputs)


def test_compare_chooses_statement_total_over_duplicate_expense_caption(monkeypatch):
    module(monkeypatch)
    from check_accounting_reference_workbook import matching_rows

    rows = [
        dict(id=k, label="Total noninterest expense")
        for k in (
            "expenses.total",
            "statement.noninterest_expense",
        )
    ]
    assert matching_rows(rows, "income", "Total noninterest expense") == [rows[1]]


def test_grove_control_venue_identity_disambiguates_pool_captions(monkeypatch):
    module(monkeypatch)
    from check_accounting_reference_workbook import matching_rows

    rows = [dict(id="investment.venue." + v, label="AUSD / USDC") for v in ("E11", "E12")]
    assert matching_rows(rows, "income", "AUSD / USDC", prime="grove", control_id="L7.E12") == [
        rows[1]
    ]
    # No venue ID in the workbook: keep the ambiguity visible.
    assert len(matching_rows(rows, "income", "AUSD / USDC", prime="grove")) == 2
    assert (
        matching_rows(
            rows, "income", "AUSD / USDC", prime="grove", control_id="L7.E14 (Diamond PAU)"
        )
        == rows
    )


def test_grove_whole_aave_control_adds_external_rewards_only_in_comparison(monkeypatch):
    module(monkeypatch)
    from check_accounting_reference_workbook import matching_rows

    from settle.revenue.entity.project import known

    rows = [
        dict(id="investment.aave.horizon_rlusd", label="Supply", metric=known("20")),
        dict(id="rewards.lending.aave.horizon_rlusd", label="Rewards", metric=known("3")),
    ]
    result = matching_rows(rows, "income", "Aave", prime="grove", control_id="L7.E1")
    assert result[0]["metric"]["value"] == "23"
    assert rows[0]["metric"]["value"] == "20"
    rows[1]["metric"] = known(reason="Missing reward source")
    result = matching_rows(rows, "income", "Aave", prime="grove", control_id="L7.E1")
    assert result[0]["metric"]["value"] is None
    assert result[0]["metric"]["known_value"] == "20"
    assert matching_rows(rows[:1], "income", "Aave", prime="grove", control_id="L7.E1") == []


def test_new_publisher_cannot_republish_a_generated_reference_statement():
    from settle.revenue.entity.store import publish

    with pytest.raises(ValueError, match="read-only historical"):
        publish(None, {"accounting_reference": {}}, "test")
