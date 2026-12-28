"""Spark's Sky-direct legs in Net change in USDS drawn, as on the Sheet (D-043, D-172)."""

from datetime import date
from decimal import Decimal

from settle.revenue.cash_flow.build import sky_direct_in_usds_drawn
from settle.revenue.cash_flow.classify import psm3_sky_direct
from settle.revenue.cash_flow.model import CHILDREN, amount, metric, subtotals, total

PSM3 = {"kind": "allocation", "label": "PSM3"}


def test_psm3_usdc_outside_ethereum_is_sky_direct_inside_the_designation():
    alm = "Spark ALM Proxy"
    assert psm3_sky_direct("arbitrum", "USDC", alm, PSM3, date(2026, 9, 1))
    assert psm3_sky_direct("base", "USDC", "Spark ALM Proxy (freezable)", PSM3, date(2025, 11, 13))
    # Before config/sky_direct_exposures.yaml's start date, other tokens, other venues, other wallets,
    # and Ethereum: allocations, as before.
    assert not psm3_sky_direct("arbitrum", "USDC", alm, PSM3, date(2025, 11, 12))
    assert not psm3_sky_direct("arbitrum", "USDS", alm, PSM3, date(2026, 9, 1))
    assert not psm3_sky_direct("arbitrum", "USDC", alm, {"kind": "allocation", "label": "Aave"}, date(2026, 9, 1))
    assert not psm3_sky_direct("arbitrum", "USDC", "Spark Rewards Multisig", PSM3, date(2026, 9, 1))
    assert not psm3_sky_direct("ethereum", "USDC", alm, PSM3, date(2026, 9, 1))


def test_sky_direct_cash_moves_from_investing_to_financing():
    metrics = {key: metric(Decimal(0)) for children in CHILDREN.values() for key in children
               if key not in CHILDREN}
    metrics["allocation-changes"] = metric(Decimal("100"))
    metrics["usds-drawn"] = metric(Decimal("-500"), complete=False, reason="attribution pending")
    metrics["usds-drawn"]["event_count"] = 3
    metrics["sky-direct-deployments"] = metric(Decimal("41"))
    metrics["sky-direct-deployments"]["event_count"] = 2
    before = subtotals(dict(metrics))
    sky_direct_in_usds_drawn(metrics)
    after = subtotals(metrics)
    assert amount(after["sky-direct-deployments"]) == 0
    assert amount(after["usds-drawn"]) == Decimal("-459")
    assert after["usds-drawn"]["status"] == "partial" and after["usds-drawn"]["event_count"] == 5
    assert after["usds-drawn"]["reason"] == "attribution pending"
    assert amount(after["net-investing"]) == amount(before["net-investing"]) - 41
    assert amount(after["net-financing"]) == amount(before["net-financing"]) + 41
    assert amount(after["net-cash-change"]) == amount(before["net-cash-change"])


def test_unknown_sky_direct_cash_leaves_usds_drawn_incomplete():
    metrics = {"usds-drawn": metric(Decimal("10")), "sky-direct-deployments": metric(None, complete=False)}
    sky_direct_in_usds_drawn(metrics)
    assert metrics["usds-drawn"]["status"] == "partial" and amount(metrics["usds-drawn"]) == 10
    assert total([("x", 1, metrics["usds-drawn"])])["status"] == "partial"
