"""Farm balances and dated rates determine earnings, not a received cash month."""

from datetime import date
from decimal import Decimal as D

import pandas as pd
import pytest

from settle.revenue.entity.chronicle import calculate
from settle.revenue.entity.grove_demand import apply
from settle.revenue.entity.project import known, validate_metric


def test_historical_chronicle_formula_uses_daily_closing_balances_and_dated_rates():
    balances = pd.DataFrame(
        [
            dict(block_date=date(2025, 12, 31), cum_balance=D(1000)),
            dict(block_date=date(2026, 1, 2), cum_balance=D(2000)),
        ]
    )
    rates = pd.DataFrame(
        [
            dict(effective_date=date(2025, 12, 31), ssr_apy=D(".04")),
            dict(effective_date=date(2026, 1, 2), ssr_apy=D(".03")),
        ]
    )
    result = calculate(balances, rates, date(2026, 1, 1), date(2026, 1, 2))
    expected = 1000 * ((1 + D(".043") * D(".2")) ** (D(1) / 365) - 1) + 2000 * (
        (1 + D(".033") * D(".2")) ** (D(1) / 365) - 1
    )
    assert abs(result["2026-01"] - expected) < D("1e-20")
    with pytest.raises(ValueError, match="precede"):
        calculate(balances.iloc[1:], rates, date(2026, 1, 1), date(2026, 1, 2))


def test_backlog_is_in_earning_months_and_chronicle_not_counted_twice():
    config = dict(
        posted_demand={"2026-04": dict(value="700", source_hash="post")},
        monthly_income={"2026-04": dict(metrics={"demand.agent_rate": known("100")})},
        chronicle_paid={"2026-04": "300"},
        chronicle_source_hash="source",
    )
    # Original monthly summaries do not carry the newer entity quality key.
    config["monthly_income"]["2026-04"]["metrics"]["demand.agent_rate"].pop("quality")
    native = dict(
        chronicle=dict(
            monthly={"2026-04": "20"},
            evidence_hash="farm",
            evidence={"original_settlement_source_hash": "source"},
        )
    )
    rows = [
        dict(id=k, metric=known(v))
        for k, v in [
            ("demand.agent_rate", "100"),
            ("demand.distribution_rewards", "600"),
            ("demand.total", "700"),
            ("statement.demand", "700"),
            ("statement.noninterest_income", "750"),
            ("demand.chronicle_points", "300"),
        ]
    ]
    result = apply(rows, native, date(2026, 4, 30), config)
    cells = {r["id"]: r["metric"] for r in result}
    for cell in cells.values():
        validate_metric(cell)
    assert cells["demand.agent_rate"]["quality"] == "supported"
    assert cells["demand.total"]["value"] == "420"
    assert cells["demand.distribution_rewards"]["value"] == "320"
    assert cells["statement.noninterest_income"]["value"] == "470"
    assert "demand.chronicle_points" not in cells
    assert apply(rows, native, date(2026, 4, 15), config) == rows
    missing = apply(rows, {}, date(2026, 4, 30), config)
    assert next(r for r in missing if r["id"] == "demand.total")["metric"]["value"] is None


def test_posted_delta_controls_over_a_rounded_diagnostic_sum():
    from settle.revenue.entity.grove_demand import sources
    from settle.revenue.entity.posted_demand import number, source_tables

    rows, _ = source_tables(
        28037,
        lambda t: t["prime"] == "grove" and t["rows"] and t["rows"][0][1:4] == ["AR", "DR", "CP"],
    )
    may = next(r for r in rows if r[0] == "MSC#9 2026-05")
    instruction = number(may[rows[0].index("Forum Sum")]) + number(may[rows[0].index("Δ")])
    assert D(sources()["2026-05"]["value"]) == instruction
    assert instruction != number(may[rows[0].index("Open-source Sum")])
