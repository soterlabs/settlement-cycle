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
    assert find(july, "demand.distribution_rewards")["value"] == "4227.47"
    october, _ = income_rows(base(), date(2026, 10, 31), c, expenses("keel"))
    assert find(october, "demand.agent_rate")["value"] == "34033.81"
    assert find(october, "demand.distribution_rewards")["applicability"] == "not_applicable"
    assert find(october, "statement.net_income")["value"] == "34033.81"
    assert not any(r["id"] == "demand.gar" for r in october)
    assert c["venues"] == []


def test_pre_reporting_periods_do_not_turn_sky_funded_costs_into_keel_expenses():
    rows, _ = income_rows(base(), date(2026, 1, 31), load("keel"), expenses("keel"))
    assert find(rows, "expenses.total")["applicability"] == "not_applicable"
    assert find(rows, "statement.net_income")["applicability"] == "not_applicable"
    assert find(rows, "demand.agent_rate")["applicability"] == "not_applicable"


def test_unsourced_solana_is_partial_coverage_even_with_available_ethereum():
    c = config()
    c["unconfigured_cash_scopes"] = ["solana"]
    rows, _, coverage = cash_rows(evidence(c, []), income(), c, {"records": []})
    assert coverage["missing_chains"] == ["solana"]
    assert find(rows, "measured-cash")["status"] == "partial"


def test_keel_initial_funding_is_capital_not_income():
    before = capital(load("keel"), date(2026, 2, 28))
    after = capital(load("keel"), date(2026, 3, 31))
    # Reviewed D-218/D-221 now establish the complete formal-capital scope;
    # prelaunch test balances are separately measured in retained earnings.
    assert before["status"] == "available" and before["value"] == "0"
    assert after["status"] == "available" and after["value"] == "10000000"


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


def test_small_published_post_retirement_rounding_survives_without_new_entitlement():
    c = deepcopy(load("keel"))
    m = c["monthly_income"]["2026-10"]["metrics"]
    m["demand.distribution_rewards"]["value"] = "0.23"
    m["demand.total"]["value"] = str(Decimal(m["demand.agent_rate"]["value"]) + Decimal("0.23"))
    rows, _ = income_rows(base(), date(2026, 10, 31), c, expenses("keel"))
    assert find(rows, "demand.distribution_rewards")["value"] == "0.23"
    assert find(rows, "demand.distribution_rewards")["quality"] == "estimate"
