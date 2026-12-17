from decimal import Decimal

import pytest

from scripts.scan_spark_conversions import CURVE_P, CURVE_S, curve_trade
from settle.revenue.spark_conversions import monthly
from settle.revenue.spark_susds_evidence import monthly as susds


@pytest.mark.parametrize(
    "cutoff,source,count,net",
    [
        ("2026-01-31", susds, 409, "1393.18"),
        ("2026-02-28", susds, 386, "-60010.51"),
        ("2026-03-31", susds, 9, "343.04"),
        ("2026-03-31", monthly, 244, "-3682.89"),
        ("2026-04-30", monthly, 1200, "-18955.17"),
        ("2026-05-31", susds, 2969, "-82519.35"),
        ("2026-11-30", monthly, 872, "-789.55"),
    ],
)
def test_execution(cutoff, source, count, net):
    row = source(cutoff)
    assert row["event_count"] == count
    assert Decimal(row["value"]).quantize(Decimal("0.01")) == Decimal(net)


def test_scope():
    assert monthly("2026-04-30", "sUSDS") is None
    assert susds("2026-04-30")["event_count"] == 512
    assert monthly("2026-11-29") is None
    assert susds("2026-02-27") is None


def test_direction_decimals_and_share_conversion():
    def event(address, *args):
        return dict(address=address, data="0x" + "".join(f"{n:064x}" for n in args))

    tx = event(CURVE_S, 1, 1100000, 0, 10**18)
    assert curve_trade(tx, lambda x, n: n * 11 // 10) == (
        "sUSDS",
        10**18,
        11 * 10**17,
        -11 * 10**17,
    )
    assert curve_trade(event(CURVE_P, 0, 10**6, 1, 10**18 - 1), None) == (
        "PYUSD",
        -(10**6),
        -(10**18),
        10**18 - 1,
    )
    with pytest.raises(ValueError):
        curve_trade(event(CURVE_P, 0, 10**6, 0, 10**6), None)
