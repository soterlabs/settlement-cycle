from decimal import Decimal

from settle.revenue.spark_susds_evidence import monthly


def test_april_curve_execution_uses_paired_cash_and_susds_legs():
    result = monthly("2026-04-30")
    assert result["event_count"] == 512
    assert Decimal(result["value"]).quantize(Decimal("0.01")) == Decimal("-173073.77")
    assert monthly("2026-04-29") is None


def test_transit_yield_is_split_at_the_month_boundary():
    june, july = map(monthly, ("2026-06-30", "2026-07-31"))
    assert [r["event_count"] for r in (june, july)] == [3, 5]
    assert [Decimal(r["value"]).quantize(Decimal("0.01")) for r in (june, july)] == [
        Decimal("25.49"),
        Decimal("355732.58"),
    ]
    assert monthly("2026-08-31") is None
