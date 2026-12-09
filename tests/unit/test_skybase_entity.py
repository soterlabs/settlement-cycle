from datetime import date
from decimal import Decimal

from settle.revenue.entity.build import cash_rows, income_rows
from settle.revenue.entity.capital import collect as capital
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.job import latest_eligible_cutoff
from settle.revenue.entity.project import known
from tests.unit.test_entity_reporting import OTHER, OWNER, config, event, evidence, find, income


def base():
    vals = {f"2026-{m:02}": known("1") for m in range(1, 13)}
    missing = {f"2026-{m:02}": known() for m in range(1, 13)}
    return {
        "lines": [
            {"id": "demand.agent_rate", "label": "AR", "values": vals},
            {"id": "demand.distribution_rewards", "label": "DR", "values": missing},
            {"id": "demand.gar", "label": "GAR", "values": missing},
            {
                "id": "investment.principal",
                "label": "Never revenue",
                "values": {m: known("10000000") for m in vals},
            },
        ]
    }


def test_skybase_closed_income_uses_published_demand_only_and_disjoint_expense_leaves():
    c = load("skybase")
    rows, _ = income_rows(base(), date(2026, 10, 31), c, expenses("skybase"))
    assert find(rows, "statement.net_revenue")["known_value"] == "331442.98"
    assert find(rows, "demand.distribution_rewards")["value"] == "102991.76"
    assert find(rows, "demand.gar")["value"] == "186004.12"
    assert not any(r["id"].startswith(("investment.", "funding.")) for r in rows)
    cost = find(rows, "expenses.total")
    assert cost["quality"] == "estimate"
    assert Decimal(find(rows, "statement.net_income")["known_value"]) == Decimal(
        "331442.98"
    ) - Decimal(cost["value"])
    assert abs(Decimal(cost["value"]) - Decimal("195892")) < Decimal(".01")
    january, _ = income_rows(base(), date(2026, 1, 31), c, expenses("skybase"))
    assert (
        find(january, "demand.gar")["value"]
        == c["monthly_income"]["2026-01"]["metrics"]["demand.gar"]["value"]
    )
    assert abs(Decimal(find(january, "expenses.total")["value"]) - Decimal("185513")) < Decimal(".50")


def test_mtd_does_not_import_full_month_revenue_or_expenses():
    rows, _ = income_rows(base(), date(2026, 10, 15), load("skybase"), expenses("skybase"))
    assert find(rows, "statement.net_revenue")["known_value"] == "1"
    assert find(rows, "expenses.total")["status"] == "unavailable"
    assert find(rows, "statement.net_income")["known_value"] == "1"


def test_skybase_capital_is_not_income_and_pre_receipt_capital_is_not_invented():
    c = load("skybase")
    assert c["venues"] == []
    assert capital(c, date(2026, 1, 31))["status"] == "unavailable"
    assert capital(c, date(2026, 2, 28))["known_value"] == "15000000"


def test_operating_remittance_estimates_respect_source_coverage_and_internal_priority():
    c = config()
    c["expense_counterparties"] = {"ethereum": {OTHER: {"through": "2026-11-02"}}}
    rows, events, _ = cash_rows(
        evidence(c, [event(1, OWNER, OTHER, 15)]), income(), c, {"records": []}
    )
    assert events[0]["line_id"] == "expenses-paid" and events[0]["quality"] == "estimate"
    assert find(rows, "expenses-paid")["value"] == "-15"
    assert find(rows, "expenses-paid")["quality"] == "estimate"
    late = event(2, OWNER, OTHER, 15)
    c["expense_counterparties"]["ethereum"][OTHER]["through"] = "2026-09-30"
    _, events, _ = cash_rows(evidence(c, [late]), income(), c, {"records": []})
    assert events[0]["line_id"] == "unclassified"


def test_demand_only_cash_has_no_allocation_rows_and_receipts_do_not_create_more_income():
    c = config()
    c["business_model"] = "demand_only"
    e = event(1, OTHER, OWNER, 15)
    p = {
        "records": [
            {
                "Tx hash": e["tx_hash"],
                "Log index": "1",
                "Receiving wallet": OWNER,
                "USDS": "15",
                "Kind": "other",
                "reporting_classification": "operating_receipt",
            }
        ]
    }
    rows, _events, _ = cash_rows(evidence(c, [e]), income(), c, p)
    assert not any(r["id"] in ["allocation-changes", "investments"] for r in rows)
    assert find(rows, "net-income")["value"] == "75"
    assert find(rows, "sky-demand-receipts")["value"] == "15"


def test_2026_worker_refreshes_final_year_after_calendar_rollover():
    assert latest_eligible_cutoff(date(2026, 12, 5)) == date(2026, 12, 4)
    assert latest_eligible_cutoff(date(2027, 1, 2)) == date(2026, 12, 31)


def test_source_and_workbook_scope_errors_fail_before_publication():
    import json
    from copy import deepcopy
    from importlib.resources import files

    import pytest

    from settle.revenue.entity.config import monthly_source, validate_expenses

    snapshot = json.loads(
        files("settle.revenue.entity").joinpath("skybase-monthly-income-2026.v1.json").read_text()
    )
    snapshot["repository"] = "somewhere/else"
    with pytest.raises(ValueError):
        monthly_source(snapshot, "skybase")
    for bad in ["prime", "cycle", "amount", "memo", "control"]:
        data = deepcopy(expenses("skybase"))
        if bad == "prime":
            data["prime"] = "grove"
        if bad == "cycle":
            data["lines"][0]["parent"] = data["lines"][1]["id"]
        if bad == "amount":
            data["lines"][2]["values"]["2026-01"] = "NaN"
        if bad == "memo":
            data["lines"][0]["source_row"] = 31
        if bad == "control":
            data["lines"][0]["values"]["2026-01"] = "99999999"
        with pytest.raises(ValueError):
            validate_expenses(data, "skybase")


def test_overlapping_worker_skips_without_starting_a_second_publication(monkeypatch, capsys):
    import sys
    from contextlib import contextmanager

    from settle.revenue.entity import job

    class Busy:
        def execute(self, query, *args):
            return self

        def fetchone(self):
            return (False,)

    @contextmanager
    def connection(**kwargs):
        yield Busy()

    monkeypatch.setattr(job, "connect", connection)
    monkeypatch.setattr(job, "load_dotenv", lambda *a: None)
    monkeypatch.setattr(
        job.signal if hasattr(job, "signal") else __import__("signal"), "alarm", lambda *a: None
    )
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "fixture")
    monkeypatch.setattr(sys, "argv", ["job", "--prime", "skybase", "--to", "2026-10-31"])
    monkeypatch.setattr(
        job, "refresh", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not publish"))
    )
    job.main()
    assert '"status": "already_running"' in capsys.readouterr().out
