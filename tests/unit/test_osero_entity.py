import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from importlib.resources import files

import pytest

from settle.revenue.entity.build import cash_rows, income_rows
from settle.revenue.entity.capital import collect as capital
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.osero import services_source
from tests.unit.test_entity_reporting import OTHER, OWNER, config, event, evidence, find, income
from tests.unit.test_skybase_entity import base


def raw(month="2026-10", end="2026-10-31"):
    return dict(
        prime_id="osero",
        period=dict(start=month + "-01", end=end),
        _revision_id="retained",
        venue_breakdown=[
            dict(
                venue_id=k,
                pricing_category=cat,
                revenue=y,
                external_revenue="0",
                sd_share="0",
                value_eom="5000000",
            )
            for k, cat, y in [("O1", "C", "10"), ("O3", "B", "25")]
        ],
    )


def test_osero_native_income_is_yield_not_principal_and_includes_gauntlet():
    r = raw()
    rows, _ = income_rows(
        base(), date(2026, 10, 31), load("osero"), expenses("osero"), {"2026-10": r}
    )
    assert find(rows, "investment.gauntlet.usdc")["value"] == "25"
    assert find(rows, "statement.investment_income")["value"] == "35"
    assert Decimal(find(rows, "expenses.total")["value"]) == Decimal("163769")
    assert not any(r["id"] == "revenue.services" for r in rows)
    assert not any(x["metric"].get("value") == "5000000" for x in rows)
    r["venue_breakdown"][1]["sd_share"] = "0.5"
    rows, _ = income_rows(
        base(), date(2026, 10, 31), load("osero"), expenses("osero"), {"2026-10": r}
    )
    assert find(rows, "investment.gauntlet.usdc")["status"] == "unavailable"


def test_pre_launch_expenses_enter_opening_balances_instead_of_2026_profit():
    rows, _ = income_rows(base(), date(2026, 1, 31), load("osero"), expenses("osero"))
    for key in [
        "demand.agent_rate",
        "investment.sparklend.usds",
        "expenses.total",
        "statement.net_income",
    ]:
        assert find(rows, key)["applicability"] == "not_applicable"
    assert "services_income" not in load("osero")


def legacy_service_input():
    c = load("osero")
    c.update(
        services_payer="0xf0e22ba1368f90e54dfd68b1442aa5aecdf6ce6a",
        services_receiver="0xd2a6e8831180e05fbf19d4c9282f3ddfa79f285c",
    )
    source = json.loads(
        files("settle.revenue.entity").joinpath("osero-services-income-2026.v1.json").read_text()
    )
    return c, source


def test_services_source_rejects_duplicate_wrong_recipient_and_double_counted_conversion():
    c, source = legacy_service_input()
    assert sum(Decimal(v) for v in source["values"].values() if v is not None) == Decimal("1095000")
    for key in ["duplicate", "recipient", "control"]:
        bad = deepcopy(source)
        if key == "duplicate":
            bad["events"].append(deepcopy(bad["events"][0]))
        if key == "recipient":
            bad["events"][0]["topic2"] = "0x" + "0" * 64
        if key == "control":
            bad["values"]["2026-03"] = "370000"
        with pytest.raises(ValueError):
            services_source(bad, c)


def test_prior_year_genesis_and_external_fundraise_are_capital_not_income():
    c = load("osero")
    january = capital(c, date(2026, 1, 31))
    march = capital(c, date(2026, 3, 31))
    assert Decimal(january["known_value"]) >= Decimal("500000")
    assert Decimal(march["known_value"]) > Decimal("12999990")
    assert march["quality"] == "supported"
    assert capital(c, date(2026, 9, 30))["known_value"] == "14095001"


def test_non_usds_financing_matches_token_as_well_as_amount_and_stays_out_of_operations():
    c = {**config(), "prime": "osero"}
    c["external_capital"] = True
    e = event(1, OTHER, OWNER, 15)
    r = {
        "Tx hash": e["tx_hash"],
        "Log index": "1",
        "Receiving wallet": OWNER,
        "USDS": "15",
        "Amount": "15",
        "Token": e["address"],
        "Kind": "other",
        "reporting_classification": "external_capital",
        "quality": "estimate",
    }
    rows, events, _ = cash_rows(evidence(c, [e]), income(), c, {"records": [r]})
    assert events[0]["line_id"] == "external-capital"
    assert find(rows, "external-capital")["value"] == "15"
    assert find(rows, "net-income")["value"] == "75"
    r["Token"] = "0x" + "f" * 40
    _, events, _ = cash_rows(evidence(c, [e]), income(), c, {"records": [r]})
    assert events[0]["line_id"] == "unclassified"


def test_retained_native_result_cannot_cross_periods():
    with pytest.raises(ValueError):
        income_rows(
            base(),
            date(2026, 10, 31),
            load("osero"),
            expenses("osero"),
            {"2026-10": raw(end="2026-10-30")},
        )


def test_fundraise_is_never_silently_lost_when_financing_capability_is_missing():
    c = config()
    e = event(1, OTHER, OWNER, 15)
    r = {
        "Tx hash": e["tx_hash"],
        "Log index": "1",
        "Receiving wallet": OWNER,
        "USDS": "15",
        "Kind": "other",
        "reporting_classification": "external_capital",
    }
    with pytest.raises(ValueError, match="financing row"):
        cash_rows(evidence(c, [e]), income(), c, {"records": [r]})


def test_services_future_coverage_does_not_certify_future_zeros():
    c, source = legacy_service_input()
    source["through"] = "2099-12-31"
    with pytest.raises(ValueError, match="completed"):
        services_source(source, c)


def test_zero_value_transfer_spam_is_not_an_unclassified_financial_gap():
    c = config()
    e = event(1, OTHER, OWNER, 0)
    rows, events, coverage = cash_rows(evidence(c, [e]), income(), c, {"records": []})
    assert events[0]["line_id"] == "internal-routing"
    assert coverage["unclassified_events"] == 0
    assert find(rows, "reconciliation-gap")["value"] is not None
