"""Approved source windows, three-statement ties and honest evidence boundaries."""

from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.reference import document, eligible, expense_input, frame
from settle.revenue.reporting_expenses import snapshot


def metric(doc, kind, key):
    return next(r["metric"] for r in doc[kind] if r["id"] == key)


def test_skybase_reference_changes_actual_items_not_just_top_level_totals():
    c = load("skybase")
    doc = document(c, date(2026, 9, 30))
    assert amount(metric(doc, "income", "expenses.marketing")) == 0
    assert amount(metric(doc, "income", "expenses.stablecoin")) == 250000
    assert amount(metric(doc, "income", "statement.gains")) == Decimal("2405.32")
    assert amount(metric(doc, "cash", "measured-cash")) == Decimal("16041842.52")
    assert amount(metric(doc, "balance", "equity.capital")) == 15000000
    assert amount(metric(doc, "cash", "reconciliation-gap")) == Decimal("9.32")
    assert amount(metric(doc, "balance", "balance-gap")) == Decimal("106.58")
    assert metric(doc, "income", "expenses.compensation")["quality"] == "estimate"
    assert doc["coverage"]["chain_coverage_rechecked"] is False
    assert doc["cash_evidence"]["source_kind"] == "approved_accounting_reference"


def test_current_earned_gar_override_ties_all_three_statements_without_changing_cash_gap():
    c = load("skybase")
    changed = document(c, date(2026, 9, 30))
    c["accounting_reference"].pop("gar_recognition")
    reference = document(c, date(2026, 9, 30))
    delta = Decimal("146359.47") - Decimal("157453")
    assert (
        amount(metric(changed, "income", "statement.net_income"))
        - amount(metric(reference, "income", "statement.net_income"))
        == delta
    )
    assert (
        amount(metric(changed, "cash", "earned-not-received"))
        - amount(metric(reference, "cash", "earned-not-received"))
        == -delta
    )
    for kind, key in [
        ("cash", "net-cash-change"),
        ("cash", "reconciliation-gap"),
        ("balance", "balance-gap"),
    ]:
        assert amount(metric(changed, kind, key)) == amount(metric(reference, kind, key))
    earned_less_receipts = Decimal("157452.96") + delta
    assert (
        amount(metric(changed, "balance", "assets.receivables"))
        - amount(metric(reference, "balance", "assets.receivables"))
        == earned_less_receipts
    )

    assert (
        amount(metric(changed, "balance", "equity.retained"))
        - amount(metric(reference, "balance", "equity.retained"))
        == earned_less_receipts
    )


def test_reference_recognition_metadata_preserves_receipt_and_remeasurement_exceptions():
    c = load("skybase")
    january = document(c, date(2026, 1, 31))
    assert metric(january, "income", "statement.net_income")["recognition"] == "accrual"
    september = document(c, date(2026, 9, 30))
    assert metric(september, "income", "expenses.stablecoin")["recognition"] == "receipt"
    assert metric(september, "income", "statement.gains")["recognition"] == "remeasurement"
    assert metric(september, "income", "demand.gar")["recognition"] == "accrual"
    assert (
        metric(september, "income", "statement.net_income")["recognition"]
        == "mixed_management_components"
    )
    march = document(c, date(2026, 3, 31))
    assert metric(march, "income", "demand.distribution_rewards")["recognition"] == "accrual"


def test_reference_does_not_replace_mtd_or_extrapolate_october_and_supports_offline_2025():
    c = load("skybase")
    assert eligible(c, date(2026, 9, 30))
    assert not eligible(c, date(2026, 9, 15))
    assert not eligible(c, date(2026, 10, 31))
    rows = frame(c, date(2025, 12, 31), "balance")
    assert next(r["metric"]["value"] for r in rows if r["id"] == "equity.retained") is not None
    with pytest.raises(ValueError, match="year"):
        document(c, date(2025, 12, 31))


def test_shared_expense_endpoint_matches_statements_and_preserves_old_selected_snapshot():
    c = load("skybase")
    old = expenses("skybase")
    new = expense_input(c, old)
    lookup = {r["id"]: r for r in new["lines"]}
    assert lookup["expenses.total"]["values"]["2026-09"] == "411217.00"
    assert lookup["expenses.marketing"]["values"]["2026-09"] == "0.00"
    assert lookup["expenses.compensation.engineering"]["values"]["2026-09"] is None
    assert (
        lookup["expenses.total"]["values"]["2026-10"]
        == next(r for r in old["lines"] if r["id"] == "expenses.total")["values"]["2026-10"]
    )
    import hashlib
    import json

    old_ref = hashlib.sha256(
        json.dumps(old, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    assert snapshot("skybase", 2026, old_ref)["snapshot"] == old
    prior = expense_input(c, old, apply_review=False)
    prior_ref = hashlib.sha256(
        json.dumps(prior, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    assert snapshot("skybase", 2026, prior_ref)["snapshot"] == prior
    assert lookup["expenses.bug_bounties"]["values"]["2026-09"] == "17500.00"
    assert snapshot("skybase", 2026)["snapshot"] == new


def test_artifact_tampering_is_rejected_before_publication():
    c = deepcopy(load("skybase"))
    c["accounting_reference"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="hash"):
        document(c, date(2026, 9, 30))


def test_later_income_keeps_observed_components_without_claiming_untracked_gains_are_zero():
    from settle.revenue.entity.build import income_rows
    from tests.unit.test_skybase_entity import base

    rows, _ = income_rows(base(), date(2026, 10, 31), load("skybase"), expenses("skybase"))
    indexed = {r["id"]: r["metric"] for r in rows}
    assert amount(indexed["statement.demand"]) == Decimal("331442.98")
    assert indexed["statement.demand"]["status"] == "available"
    assert indexed["statement.gains"]["status"] == "unavailable"
    assert indexed["statement.net_revenue"]["status"] == "partial"
    assert amount(indexed["statement.net_revenue"]) == Decimal("331442.98")
    assert indexed["statement.net_income"]["status"] == "partial"


def test_reference_job_does_not_claim_to_collect_new_chain_events(monkeypatch):
    from settle.revenue.entity import job

    monkeypatch.setattr(
        job.collector, "collect", lambda *a, **k: pytest.fail("Unexpected chain scan")
    )
    revision, doc = job.refresh(None, "skybase", date(2026, 9, 30), "test", "/unused", dry_run=True)
    assert revision is None and doc["events"] == []
    assert doc["accounting_reference"]["commit"] == "6f937d8fb343de3b0f2a91d00c6f7c8af0d4ebb7"


def test_direct_dr_accrual_moves_prior_year_revenue_to_opening_without_changing_cash():
    c = load("skybase")
    original = deepcopy(c)
    original["accounting_reference"].pop("direct_dr_accrual")
    for cutoff, delta in [
        (date(2026, 1, 31), Decimal("215996.55")),
        (date(2026, 3, 31), Decimal("-1680846.40")),
    ]:
        changed, old = document(c, cutoff), document(original, cutoff)
        assert (
            amount(metric(changed, "income", "statement.net_income"))
            - amount(metric(old, "income", "statement.net_income"))
            == delta
        )
        assert (
            amount(metric(changed, "cash", "earned-not-received"))
            - amount(metric(old, "cash", "earned-not-received"))
            == -delta
        )
        for key in ["net-cash-change", "measured-cash", "reconciliation-gap"]:
            assert amount(metric(changed, "cash", key)) == amount(metric(old, "cash", key))
        assert amount(metric(changed, "balance", "balance-gap")) == amount(
            metric(old, "balance", "balance-gap")
        )
    from settle.revenue.entity.reference import opening_retained

    assert amount(opening_retained(c)) - amount(opening_retained(original)) == Decimal("1464849.85")
    assert (
        metric(document(c, date(2026, 1, 31)), "income", "demand.distribution_rewards")["quality"]
        == "estimate"
    )
    assert amount(metric(document(c, date(2026, 9, 30)), "balance", "equity.retained")) == amount(
        metric(document(original, date(2026, 9, 30)), "balance", "equity.retained")
    )
