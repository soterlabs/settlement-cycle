from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest

from settle.revenue.entity.build import cash_rows, income_rows
from settle.revenue.entity.capital import collect as capital
from settle.revenue.entity.config import expenses, load
from tests.unit.test_entity_reporting import config, evidence, find, income
from tests.unit.test_skybase_entity import base


def test_wind_down_does_not_erase_treasury_runoff_or_published_july_rewards():
    c = load("keel")
    july, _ = income_rows(base(), date(2026, 7, 31), c, expenses("keel"))
    assert find(july, "demand.distribution_rewards")["value"] == "4227.11"
    october, _ = income_rows(base(), date(2026, 10, 31), c, expenses("keel"))
    assert find(october, "demand.agent_rate")["value"] == "34033.81"
    assert find(october, "demand.distribution_rewards")["applicability"] == "not_applicable"
    assert find(october, "statement.net_income")["value"] == "34033.81"
    assert not any(r["id"] == "demand.gar" for r in october)
    assert c["venues"] == []


def test_supported_expense_aggregate_survives_unknown_staff_function_split_once():
    rows, _ = income_rows(base(), date(2026, 1, 31), load("keel"), expenses("keel"))
    assert find(rows, "expenses.compensation")["value"] == "198603"
    assert find(rows, "expenses.compensation.engineering")["value"] is None
    assert Decimal(find(rows, "expenses.total")["value"]) == Decimal("248603")
    assert Decimal(find(rows, "statement.net_income")["value"]) == Decimal("28500.23") - Decimal(
        "248603"
    )
    for r in rows:
        if r["id"].startswith("expenses."):
            assert r["metric"]["quality"] == "estimate"


def test_unsourced_solana_is_partial_coverage_even_with_available_ethereum():
    c = config()
    c["unconfigured_cash_scopes"] = ["solana"]
    rows, _, coverage = cash_rows(evidence(c, []), income(), c, {"records": []})
    assert coverage["missing_chains"] == ["solana"]
    assert find(rows, "measured-cash")["status"] == "partial"


def test_keel_initial_funding_is_capital_not_income():
    assert capital(load("keel"), date(2026, 2, 28))["known_value"] is None
    assert capital(load("keel"), date(2026, 3, 31))["known_value"] == "10000000"


@pytest.mark.parametrize("field", ["value", "known_value"])
def test_conflicting_post_retirement_dr_is_not_silently_discarded(field):
    c = deepcopy(load("keel"))
    c["monthly_income"]["2026-10"]["metrics"]["demand.distribution_rewards"]["value"] = None
    c["monthly_income"]["2026-10"]["metrics"]["demand.distribution_rewards"][field] = "1"
    with pytest.raises(ValueError, match="retired"):
        income_rows(base(), date(2026, 10, 31), c, expenses("keel"))


def test_exact_receipt_amount_does_not_upgrade_provisional_economic_purpose():
    from tests.unit.test_entity_reporting import OTHER, OWNER, event

    c = config()
    e = event(1, OTHER, OWNER, 15)
    registry = {
        "records": [
            {
                "Tx hash": e["tx_hash"],
                "Log index": "1",
                "Receiving wallet": OWNER,
                "USDS": "15",
                "Kind": "other",
                "reporting_classification": "operating_receipt",
                "quality": "estimate",
                "Source": "Operating advance; economic purpose provisional",
            }
        ]
    }
    rows, events, _ = cash_rows(evidence(c, [e]), income(), c, registry)
    assert events[0]["quality"] == "estimate"
    assert events[0]["reason"] == "Operating advance; economic purpose provisional"
    assert find(rows, "sky-demand-receipts")["quality"] == "estimate"
