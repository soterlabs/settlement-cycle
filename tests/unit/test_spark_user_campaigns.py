from decimal import Decimal

from settle.revenue.cash_flow.build import expense_inputs
from settle.revenue.cash_flow.config import expenses
from settle.revenue.cash_flow.model import amount, metric
from settle.revenue.reporting_expenses import snapshot
from settle.revenue.spark_opening_equity import project

# The original dashboard expense revision is part of existing CSV selections.
LEGACY = "0a886200d56bedc3fbf533f0bd2acc55f0ca98165421594cee3043401fcc15ae"
CAMPAIGNS_ONLY = "61008e9c2b95f8e1dfd10e3a716d5602c0ef0af11428ea626d0b79b4438b0803"
# The revision the approved Spark income statement of 9 Dec 2026 embeds.
APPROVED = "b992e11693a56a7ffee7a5afa4af1234cccc14a52c9f7e283e251f1aabdd14a9"


def test_campaigns_flow_through_expense_cash_addback_and_awards():
    amounts = dict(
        zip(
            ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05"),
            map(Decimal, ("182089.32", "99763.33", "43010.25", "127002.24", "51818.67")),
            strict=True,
        )
    )
    selected = snapshot("spark", 2026)
    assert selected["snapshot"]["id"] == "spark-expenses-2026.v4"
    assert snapshot("spark", 2026, APPROVED)["snapshot"]["id"] == "spark-expenses-2026.v3"
    assert snapshot("spark", 2026, CAMPAIGNS_ONLY)["snapshot"]["id"] == "spark-expenses-2026.v2"
    assert snapshot("spark", 2026, selected["revision_id"]) == selected
    assert snapshot("spark", 2026, LEGACY)["snapshot"] == expenses()

    periods = [{"key": month} for month in amounts]
    reviewed_cash, legacy_cash = [], []
    for month, increase in amounts.items():
        total, cash, addback, revision = expense_inputs(month)
        previous_total, previous_cash, previous_addback, _ = expense_inputs(month, reviewed=False)
        incentives = Decimal("500000") if month == "2026-04" else Decimal(0)
        assert total - previous_total == increase + incentives
        assert addback - previous_addback == increase
        assert cash - previous_cash == incentives
        assert revision == selected["revision_id"]
        reviewed_cash.append(addback)
        legacy_cash.append(previous_addback)

    def closing_awards(addbacks):
        values = {
            period["key"]: metric(value) for period, value in zip(periods, addbacks, strict=True)
        }
        report = project(
            "2026-05",
            periods,
            {
                "token-incentives": {"values": values},
                "contributor-spk": {"values": {period["key"]: metric("0") for period in periods}},
            },
        )
        return amount(report["token_awards"])

    assert closing_awards(reviewed_cash) - closing_awards(legacy_cash) == Decimal("503683.81")
    total, cash, addback, _ = expense_inputs("2026-06")
    previous_total, previous_cash, previous_addback, _ = expense_inputs("2026-06", reviewed=False)
    assert cash - previous_cash == Decimal("650424")
    # D-052: the 20m SPK given to the June liquidity is an own-token expense, not cash.
    assert addback - previous_addback == Decimal("393819.84")
    assert total - previous_total == Decimal("650424") + Decimal("393819.84")
    assert expense_inputs("2026-11")[:3] == (Decimal("1263265.59"), Decimal("1263265.59"), Decimal("0"))
    assert expense_inputs("2026-11", reviewed=False)[:3] == (None, None, None)
    for month in ("2026-09", "2026-10", "2026-12"):
        assert expense_inputs(month)[:3] == expense_inputs(month, reviewed=False)[:3]


def test_scheduled_cash_replay_selects_only_stale_completed_campaign_months():
    from datetime import date
    from unittest.mock import Mock

    from settle.revenue.cash_flow.config import REVIEW_POLICY
    from settle.revenue.cash_flow.job import pending_expense_replays

    january, february, march = (date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31))
    current = snapshot("spark", 2026)["revision_id"]
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = [(january, current), (february, LEGACY)]
    assert pending_expense_replays(conn, date(2026, 4, 17), REVIEW_POLICY) == {february, march}
    assert conn.execute.call_args.args[1] == (REVIEW_POLICY, [january, february, march])
    assert date(2026, 6, 30) in pending_expense_replays(conn, date(2026, 7, 1), REVIEW_POLICY)
