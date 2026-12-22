from settle.revenue.cash_flow.model import amount, metric
from settle.revenue.spark_payables import POLICY, V1, project


def test_operating_payables_require_continuous_expense_history():
    periods = [{"key": "2026-02", "actual_cutoff": "2026-02-28"}]
    lines = {
        "expenses-booked": {"values": {"2026-01": metric(1200000), "2026-02": metric(1300000)}},
        "expenses-paid": {
            "values": {
                "2026-01": metric("-1381194.89", complete=False),
                "2026-02": metric("-928590.34"),
            }
        },
    }
    result = project("2026-02", periods, lines, POLICY)
    assert result["status"] == "partial"
    # v2 (505f039): the Sheet's February accrual. v1 (afd038b) stays reproducible.
    assert str(amount(result)) == "1385584.87"
    assert str(amount(project("2026-02", periods, lines, V1))) == "1270784.44"
    periods[0]["actual_cutoff"] = "2026-02-12"
    assert amount(project("2026-02", periods, lines, POLICY)) is None
    del lines["expenses-booked"]["values"]["2026-01"]
    assert amount(project("2026-01", periods, lines, POLICY)) is None
