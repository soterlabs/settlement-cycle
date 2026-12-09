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
