"""Receipt dates, noncash funding and source-backed historical corrections."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.revenue.cash_flow.accounting_bridge import apply, sky_obligation
from settle.revenue.cash_flow.model import amount, metric
from settle.revenue.issuer_periods import allocate


def test_payment_day_starts_next_period_and_claim_rolls_into_receipt():
    p = [dict(date="2026-02-01", amount="1740"), dict(date="2026-03-01", amount="280")]
    jan = allocate(
        "pyusd", date(2026, 1, 1), date(2026, 1, 31), p, observed_through=date(2026, 3, 2)
    )
    feb = allocate(
        "pyusd", date(2026, 2, 1), date(2026, 2, 28), p, observed_through=date(2026, 3, 2)
    )
    assert jan["status"] == feb["status"] == "available"
    assert D(feb["value"]) == 280
    assert D(jan["closing_receivable_usd"]) == 1740
    assert D(feb["opening_receivable_usd"]) == 1740
    assert D(feb["period_receipts_usd"]) == 1740
    assert D(feb["closing_receivable_usd"]) == 280
    assert D(feb["opening_receivable_usd"]) + D(feb["value"]) - D(feb["period_receipts_usd"]) == D(
        feb["closing_receivable_usd"]
    )


def test_no_next_payment_is_missing_not_zero_or_prepaid_and_same_day_transfers_group():
    p = [dict(date="2026-09-02", amount="1"), dict(date="2026-09-02", amount="121329")]
    aug = allocate(
        "rlusd", date(2026, 8, 1), date(2026, 8, 31), p, observed_through=date(2026, 9, 3)
    )
    assert aug["status"] == "available"
    assert abs(D(aug["value"]) - D(121330) * 5 / 6) < D("1e-20")
    sep = allocate(
        "rlusd", date(2026, 9, 1), date(2026, 9, 30), p, observed_through=date(2026, 10, 1)
    )
    assert sep["status"] == "partial"
    assert sep["closing_receivable_usd"] is None
    assert D(sep["value"]) > 0
    with pytest.raises(ValueError):
        allocate(
            "rlusd",
            date(2026, 9, 1),
            date(2026, 9, 30),
            [dict(date="2026-10-02", amount="1")],
            observed_through=date(2026, 10, 1),
        )


def test_bridge_reverses_each_yield_once_and_preserves_nonloan_external_receipts():
    cells = {
        "statement.interest": metric("120"),
        "investment.anchorage": metric("20"),
        "fees.curator": metric("7"),
        "fees.sparklend": metric("8"),
        "fees.sparklend.nonstable": metric("3"),
    }
    programs = {
        key: dict(
            status="available",
            basis="issuer_observed_payment_period_daily_accrual.v1",
            opening_receivable_usd="0",
            closing_receivable_usd="5",
            payment_digest="a" * 64,
        )
        for key in ("pyusd", "rlusd")
    }
    income = dict(
        lines=[dict(id=k) for k in cells],
        issuer_periods=[dict(month="2026-01", through="2026-01-31", programs=programs)],
    )
    metrics = {"external-receipts": metric("24")}
    entries = [dict(id="tx:loan-interest", line_id="external-receipts", amount_usd="20")]
    apply(metrics, cells.__getitem__, income, dict(entries=entries), date(2026, 1, 31))
    assert amount(metrics["issuer-rewards-noncash"]) == -10
    assert amount(metrics["allocation-yield-kept"]) == -102  # -120 +20 -7 -8 +3 +10
    assert amount(metrics["external-receipts"]) == 4
    assert amount(metrics["sky-settlement-noncash"]) is not None
    assert amount(sky_obligation(date(2026, 12, 8))) is None


def test_issuer_collection_uses_chain_transfers_not_formula_and_merges_same_day(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from settle.revenue import spark_onchain
    from settle.revenue.issuer_periods import collect

    monkeypatch.setattr(spark_onchain, "certified_boundary", lambda *a: 100)
    receipts = [
        SimpleNamespace(
            block_time=int(datetime(2026, 9, 2, tzinfo=UTC).timestamp()),
            data=hex(v * 10**6),
            transaction_hash="0x" + str(i) * 64,
            block_number=99,
            log_index=i,
        )
        for i, v in enumerate([1, 121329])
    ]
    monkeypatch.setattr(spark_onchain, "fetch_logs", lambda *a, **k: receipts)
    monkeypatch.setattr("settle.revenue.spark_reconciliation.unique", lambda rows: rows)
    venue = SimpleNamespace(
        incentive=dict(
            program="rlusd",
            receipt_sources=[
                dict(token="0x" + "1" * 40, payer="0x" + "2" * 40, recipient="0x" + "3" * 40)
            ],
        ),
        token=SimpleNamespace(decimals=6),
    )
    source = SimpleNamespace(period=SimpleNamespace(start=date(2026, 8, 1), end=date(2026, 8, 31)))
    result = collect(source, venue)
    assert result["status"] == "available"
    assert result["period_receipts_usd"] == "0"
    assert len(result["payments"]) == 2
    assert len(result["periods"]) == 1
    assert D(result["closing_receivable_usd"]) > 101108


def test_issuer_only_completion_preserves_other_sources_without_recursive_history(monkeypatch):
    from copy import deepcopy
    from types import SimpleNamespace

    from settle.revenue import issuer_periods
    from settle.revenue import spark_reporting_job as job

    cfg = SimpleNamespace(incentive={"program": "pyusd"})
    monkeypatch.setattr(job, "load_prime_by_id", lambda _: SimpleNamespace(venues=[cfg]))
    monkeypatch.setattr(job, "Source", lambda *a, **k: object())
    old = dict(
        issuer_income={"pyusd": dict(status="available", value="3", basis="old-formula")},
        closing_pins={"ethereum": 100},
        opening_pins={"ethereum": 90},
        untouched={"native": 123},
    )
    saved = dict(
        document=deepcopy(old), revision_id="a" * 64, publication_order=1, cutoff="2026-01-31"
    )
    monkeypatch.setattr(job.spark_reporting_store, "year_rows", lambda *a: [saved])
    monkeypatch.setattr(
        issuer_periods, "collect", lambda *a: dict(basis=issuer_periods.BASIS, value="4")
    )
    one = job.refresh_issuer_periods(None, date(2026, 1, 31))
    saved["document"] = deepcopy(one)
    two = job.refresh_issuer_periods(None, date(2026, 1, 31))
    assert one["issuer_income"] == two["issuer_income"]
    assert two["issuer_income"]["pyusd"]["formula_control"] == old["issuer_income"]["pyusd"]
    assert one["untouched"] == two["untouched"] == old["untouched"]


def test_spark_duplicate_charge_is_a_single_earned_month_cost_only_on_new_sources():
    from settle.revenue.financial import metric as income_metric
    from settle.revenue.financial_spark_review import prepare
    from tests.unit.test_spark_review_november import statement

    s = statement()
    for r in s["lines"]:
        r["values"] = {"2026-05": r["values"]["2026-01"]}
    s["periods"] = [dict(key="2026-05", state="complete", expected_cutoff="2026-05-31")]
    s["lines"].extend(
        [
            dict(id="funding.base", values={"2026-05": income_metric("100")}),
            dict(
                id="funding.sky.net",
                components=[dict(id="funding.base", sign=1)],
                values={"2026-05": income_metric("100")},
            ),
        ]
    )
    saved = dict(
        cutoff="2026-05-31",
        revision_id="a" * 64,
        document={
            "issuer_income": {"pyusd": {"basis": "issuer_observed_payment_period_daily_accrual.v1"}}
        },
    )
    prepare(s, [saved])
    funding = next(r for r in s["lines"] if r["id"] == "funding.sky.net")
    assert D(funding["values"]["2026-05"]["value"]) == 220937
    assert [c["id"] for c in funding["components"]].count(
        "funding.sky.duplicate_settlement_charge"
    ) == 1


def test_daily_worker_revisits_unfinalized_month_ends_not_obsolete_mtd_cuts(monkeypatch):
    from settle.revenue import spark_reporting_job as job

    def record(cutoff, order, status):
        return dict(
            cutoff=cutoff,
            publication_order=order,
            document=dict(
                issuer_income={
                    "pyusd": dict(
                        status=status, basis="issuer_observed_payment_period_daily_accrual.v1"
                    )
                }
            ),
        )

    rows = [
        record("2026-01-31", 1, "partial"),
        record("2026-02-28", 2, "partial"),
        record("2026-02-28", 3, "available"),
        record("2026-01-15", 4, "partial"),
    ]
    monkeypatch.setattr(job.spark_reporting_store, "year_rows", lambda *a: rows)
    assert job.pending_issuer_dates(None, date(2026, 3, 8)) == {date(2026, 1, 31)}


def test_cash_worker_republishes_prior_month_when_issuer_dependency_changed():
    from settle.revenue.cash_flow.job import pending_issuer_replays

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Conn:
        def execute(self, sql, args):
            if "reporting_spark_components" in sql:
                return Result(
                    [
                        (
                            date(2026, 1, 31),
                            "new",
                            {"pyusd": {"basis": "issuer_observed_payment_period_daily_accrual.v1"}},
                        ),
                        (
                            date(2026, 2, 28),
                            "same",
                            {"pyusd": {"basis": "issuer_observed_payment_period_daily_accrual.v1"}},
                        ),
                    ]
                )
            return Result([(date(2026, 1, 31), "old"), (date(2026, 2, 28), "same")])

    assert pending_issuer_replays(Conn(), date(2026, 3, 8), "spark-cash-flow.events.v2") == {
        date(2026, 1, 31)
    }


def test_staking_delivery_offsets_only_matching_reversal():
    from settle.revenue.cash_flow.accounting_bridge import net_staking_receipt
    from settle.revenue.cash_flow.model import amount, metric
    from settle.revenue.spark_sky_staking import URN, USDS

    entry = dict(chain="ethereum", token=USDS, id="delivery", line_id="external-receipts",
                 amount_usd="3", classification_evidence={"source_revision": "receipt"})
    entry["from"] = URN
    bridge = dict(metric(-11), sky_staking_income_component=metric(4), approved_msc_component=metric(-7))
    cells = {"external-receipts": metric(9), "earned-not-received": bridge}
    net_staking_receipt(cells, {"entries": [entry]})
    assert amount(cells["external-receipts"]) == 9
    entry["amount_usd"] = "4"
    net_staking_receipt(cells, {"entries": [entry]})
    assert amount(cells["external-receipts"]) == 5
    assert amount(cells["earned-not-received"]) == -7
    assert amount(cells["earned-not-received"]["approved_msc_component"]) == -7
