from datetime import date

from settle.revenue import spark_payables
from settle.revenue.cash_flow import partner_share as share
from settle.revenue.cash_flow.classify import collect_ledger
from settle.revenue.cash_flow.collector import TRANSFER
from settle.revenue.cash_flow.model import amount, metric
from tests.unit.test_cash_flow import event


def test_partner_share_receipt_and_opening_liability():
    assert amount(share.outstanding(date(2026, 1, 31), "cash:test")) == 78394
    assert amount(share.outstanding(date(2026, 2, 12), "cash:test")) == 78394
    assert amount(share.outstanding(date(2026, 2, 13), "cash:test")) == 0
    e = event(24450349, TRANSFER, 78394 * 10**18, None,
              src="0x3300f198988e4c9c63f75df86de36421f06af8c4",
              dst="0x1369f7b2b38c76b6478c0f0e66d94923421891ba")
    e.update(timestamp=1771015739, log_index=228, tx_hash=share.PAYMENT.split(":")[1],
             address="0xdc035d45d973e3ec169d2276ddab16f1e407384f")
    evidence = {"chains": {"ethereum": {"events": [e]}}}
    row, = collect_ledger(evidence)["entries"]
    assert row["line_id"] == share.LINE and row["amount_usd"] == "-78394"
    e["log_index"] = 229
    assert collect_ledger(evidence)["entries"][0]["line_id"] == "expenses-paid"


def test_reclassified_cash_preserves_operating_accrual():
    periods = [{"key": "2026-01"}, {"key": "2026-02", "actual_cutoff": "2026-02-28"}]
    lines = {k: {"values": {"2026-01": metric(0), "2026-02": metric(v)}}
             for k, v in [("expenses-paid", -78395), ("expenses-booked", 0)]}
    old = spark_payables.project("2026-02", periods, lines, spark_payables.POLICY)
    lines["expenses-paid"]["values"]["2026-02"] = metric(-1)
    lines[share.LINE] = {"values": {"2026-02": metric(-78394)}}
    new = spark_payables.project("2026-02", periods, lines, spark_payables.POLICY)
    assert amount(old) == amount(new)
