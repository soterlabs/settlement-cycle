import gzip
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from settle.revenue.msc_gross_ledger import funding_correction, manifest, project, validate


@pytest.fixture
def proofs():
    with gzip.open(Path(__file__).parents[1] / "fixtures/spark_msc_gross_receipts.json.gz") as f:
        return json.load(f)


def test_september_has_both_gross_balances_not_their_net(proofs):
    r = project(date(2026, 9, 30), proofs, manifest("v1"))
    assert r["status"] == "available"
    assert r["receivable"] == "4218121"
    assert r["payable"] == "11627438"
    assert [x["cycle"] for x in r["rows"] if x["outstanding"]] == [13]


def test_opening_carryover_remains_until_actual_execution(proofs):
    assert project(date(2026, 1, 31), proofs, manifest("v1"))["receivable"] == "8459163"
    assert project(date(2026, 1, 31), proofs, manifest("v1"))["payable"] == "33626465"
    r = project(date(2026, 2, 2), proofs, manifest("v1"))
    assert r["receivable"] == "1387824"
    assert not r["rows"][0]["outstanding"]


def test_reconciliation_posts_explain_sheet_differences(proofs):
    from decimal import Decimal as D

    for month, expected in [(6, ("9746443", "16923682")), (7, ("4442924", "9465419"))]:
        r = project(date(2026, month, 30 if month == 6 else 31), proofs, manifest("v1"))
        assert r["status"] == "available"
        assert (r["receivable"], r["payable"]) == expected
        note = next(x for x in r["rows"] if x["outstanding"])["reconciliation"]
        assert D(note["demand_usds"]) + D(note["prime_supply_usds"]) == D(
            note["receivable_correction_usds"]
        )
        assert D(note["prime_supply_usds"]) + D(note["sky_supply_usds"]) == D(
            note["payable_correction_usds"]
        )
        assert D(r["receivable"]) == D(note["sheet_receivable_usds"]) + D(
            note["receivable_correction_usds"]
        ) + D(note["receivable_rounding_residual_usds"])
        assert D(r["payable"]) == D(note["sheet_payable_usds"]) + D(note["payable_correction_usds"])


def test_unreviewed_recognition_still_stays_partial(proofs):
    policy = deepcopy(manifest("v1"))
    next(r for r in policy["records"] if r["cycle"] == 10)["recognition_review"] = "pending"
    assert project(date(2026, 6, 30), proofs, policy)["status"] == "partial"


def test_missing_execution_or_uncovered_period_is_not_zero(proofs):
    assert project(date(2026, 10, 31), proofs, manifest("v1"))["status"] == "unavailable"
    proofs.pop(next(iter(proofs)))
    r = project(date(2026, 9, 30), proofs, manifest("v1"))
    assert r["status"] == "unavailable" and "receivable" not in r


@pytest.mark.parametrize(
    "mutation", ["duplicate", "failed", "date", "recipient", "rate", "wrong_urn"]
)
def test_bad_proofs_or_duplicates_rejected(proofs, mutation):
    policy = deepcopy(manifest("v1"))
    tx = policy["records"][-1]["execution_tx"]
    proof = proofs[tx]
    if mutation == "duplicate":
        policy["records"].append(policy["records"][-1])
    elif mutation == "failed":
        proof["receipt"]["status"] = "0x0"
    elif mutation == "date":
        proof["block"]["timestamp"] = hex(1)
    elif mutation == "rate":
        proof["ilk_result"] = "0x" + "0" * 320
    else:
        for log in proof["receipt"]["logs"]:
            if mutation == "recipient" and len(log["topics"]) == 3:
                log["topics"][2] = "0x" + "0" * 64
            if mutation == "wrong_urn" and log["topics"][0].startswith("0x7bab3f40"):
                log["data"] = log["data"].replace(
                    "691a6c29e9e96dd897718305427ad5d534db16ba", "0" * 40
                )
    with pytest.raises(ValueError):
        project(date(2026, 9, 30), proofs, policy)


def test_stored_totals_are_recomputed(proofs):
    day = date(2026, 9, 30)
    doc = dict(cutoff=str(day), policy=manifest("v1"), proofs=proofs, result=project(day, proofs, manifest("v1")))
    validate(doc)
    doc["result"]["payable"] = "0"
    with pytest.raises(ValueError):
        validate(doc)

def test_reconciliation_iv_only_recognizes_the_sky_charge_in_earned_months():
    expected = {
        date(2026, 6, 30): "-107273.55",
        date(2026, 7, 31): "643563.16",
        date(2026, 8, 31): "-103.42",
        date(2026, 9, 30): "-92.14",
    }
    assert {cutoff: funding_correction(cutoff)["value"] for cutoff in expected} == expected
    assert funding_correction(date(2026, 7, 30)) is None
    assert funding_correction(date(2026, 10, 31)) is None
    assert funding_correction(date(2026, 11, 23)) is None
