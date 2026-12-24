from decimal import Decimal

from settle.revenue.spark_stable_scope import monthly


def test_ops_burn_excludes_only_earned_interest():
    # Ops withdrew 500k, not an operating expense or a change in interest.
    assert monthly("2026-04-30")["adjustments"]["usdc"] == "-2425.613323"
    assert monthly("2026-06-30")["adjustments"]["usdc"] == "-548.652876"


def test_satellite_flows_and_cutoffs():
    assert monthly("2026-09-29") is None
    assert monthly("2026-12-31") is None
    assert monthly("2026-10-31")["adjustments"] == {"usdc": "171237.506698", "usdt": "13904.75796"}
    assert monthly("2026-11-30")["adjustments"] == {"usdc": "177259.499361", "usdt": "21449.745417"}
    september = monthly("2026-09-30")
    assert september["adjustments"] == {"usdc": "589.335285", "usdt": "946.441435"}
    assert sum(map(Decimal, september["adjustments"].values())) == Decimal("1535.776720")
