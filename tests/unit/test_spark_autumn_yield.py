from copy import deepcopy
from decimal import Decimal

import pytest

from settle.revenue import spark_autumn_yield as source
from settle.revenue.spark_rlusd_conversion import monthly


@pytest.mark.parametrize(
    "day,interest,swap",
    [
        ("2026-10-31", "153236.930133", "-58514.981525783878204369"),
        ("2026-11-30", "125127.342728", "-35873.649221595063329494"),
    ],
)
def test_reviewed_month(day, interest, swap):
    assert Decimal(source.monthly(day)["value"]) == Decimal(interest)
    assert Decimal(monthly(day)["value"]) == Decimal(swap)
    assert source.monthly(day)["source_paths"] == monthly(day)["source_paths"]


def test_scope():
    assert not monthly("2026-10-30")
    assert not source.monthly("2026-12-08")
    assert Decimal(monthly("2026-09-30")["value"]) == Decimal("-12867.476848706394235017")


@pytest.mark.parametrize("kind", ["flows", "swaps"])
def test_cannot_reuse_event(kind):
    data = deepcopy(source.evidence())
    data[kind].append(data[kind][0])
    with pytest.raises(ValueError):
        source.calculate(data, source.MONTHS[0])


def test_capital_not_income():
    data = deepcopy(source.evidence())
    day = source.MONTHS[0]
    before = source.calculate(data, day)
    data["stocks"][1][2] += 10**12
    data["flows"][0][-2] += 10**12
    assert source.calculate(data, day) == before
    data["flows"].pop(0)
    with pytest.raises(ValueError, match="share movement"):
        source.calculate(data, day)
