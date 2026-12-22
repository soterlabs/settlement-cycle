import gzip
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from settle.revenue.cash_flow.config import load
from settle.revenue.cash_flow.model import metric
from settle.revenue.cash_flow.receivable import earned_entitlement
from settle.revenue.msc_gross_ledger import manifest, project, validate
from settle.revenue.spark_launch_liquidity import monthly
from settle.revenue.spark_opening_equity import POLICY
from settle.revenue.spark_opening_equity import project as equity

FIXTURES = Path(__file__).parents[1] / "fixtures"


def proofs():
    p = json.load(gzip.open(FIXTURES / "spark_msc_gross_receipts.json.gz", "rt"))
    p.update(json.load(gzip.open(FIXTURES / "spark_msc14_receipt.json.gz", "rt")))
    return p


def test_earned_month_gross_conserves_executed_amounts_and_retains_old_pins():
    p = proofs()
    for r in manifest()["records"]:
        for leg, expected in [
            ("receivable", "expected_send_usds"),
            ("payable", "expected_mint_usds"),
        ]:
            assert sum(D(c["amount"]) for c in r["components"][leg]) == D(r[expected])
    old = manifest("v1")
    old_result = project(date(2026, 9, 30), p, old)
    assert old_result["receivable"] == "4218121"
    validate(dict(policy=old, proofs=p, cutoff="2026-09-30", result=old_result))
    new = project(date(2026, 9, 30), p)
    assert D(new["receivable"]) == D("4467262.52")
    assert D(new["payable"]) == D("12412673.57")
    # Corrections belong to earlier months, not the November execution month.
    assert earned_entitlement(date(2026, 9, 30))["basis"] == "approved_msc_earned_month_v2"
    oct_result = project(date(2026, 10, 31), p)
    assert D(oct_result["receivable"]) == D("4188099")


def test_component_tampering_cannot_change_obligation():
    policy = deepcopy(manifest())
    policy["records"][-1]["components"]["receivable"][1]["amount"] = "0"
    with pytest.raises(ValueError, match="components differ"):
        project(date(2026, 9, 30), proofs(), policy)


def test_opening_equity_is_not_a_balance_sheet_plug():
    periods = [dict(key=f"2026-{m:02}") for m in range(1, 8)]
    lines = {
        k: dict(values={p["key"]: metric(v) for p in periods})
        for k, v in [("token-incentives", "100"), ("contributor-spk", "200"), ("buybacks", "-10")]
    }
    result = equity("2026-07", periods, lines)
    assert D(result["token_awards"]["value"]) == D("85141427.05")
    assert D(result["buybacks_equity"]["value"]) == -70
    assert result["opening_earnings"]["value"] == "-68392290.84"
    assert result["opening_earnings"]["quality"] == "estimate"
    assert POLICY["approval"] in result["opening_earnings"]["source_paths"]
    del lines["contributor-spk"]["values"]["2026-03"]
    assert equity("2026-07", periods, lines)["token_awards"]["status"] == "partial"


def test_legacy_opening_projection_uses_selected_document_instead_of_current_policy(monkeypatch):
    from settle.revenue import spark_opening_equity as opening
    from settle.revenue.verification import digest

    # Synthetic historical document tests compatibility without shipping a
    # financial-statement opening balance as a production input.
    historical = dict(
        version="spark-opening-equity.2025-12.v1",
        basis="historical source",
        source="stored:v1",
        token_awards="10",
        opening_buybacks="-2",
        opening_earnings="5",
        opening_capital="20",
        cash_awards={},
    )
    monkeypatch.setattr(opening, "LEGACY_POLICY_HASH", digest(historical))
    projected = opening.project("2026-01", [], {}, historical)
    assert projected["opening_earnings"]["value"] == "5"
    assert projected["token_awards"]["value"] == "10"
    historical["opening_earnings"] = "999"
    with pytest.raises(ValueError, match="Unreviewed"):
        opening.project("2026-01", [], {}, historical)
    assert "reference_commit" not in POLICY


def test_new_stock_publication_cannot_reuse_historical_opening_totals(monkeypatch):
    from settle.revenue import balance_sheet_store

    monkeypatch.setattr(balance_sheet_store, "validate", lambda document: document)
    # Even a document accepted by the historical reader cannot feed a new
    # publisher. None as connection proves rejection happens before any SQL.
    with pytest.raises(ValueError, match="read-only"):
        balance_sheet_store.publish(None, {"opening_equity": {"version": "historical"}}, "test")


def test_spark_stock_job_holds_publication_without_the_current_opening_policy(monkeypatch):
    from types import SimpleNamespace

    from settle.revenue import balance_sheet_job

    conn = SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: None))
    monkeypatch.setattr(balance_sheet_job, "collect", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        balance_sheet_job, "publish", lambda *args: pytest.fail("Unsafe stock publication")
    )
    with pytest.raises(ValueError, match="requires the approved opening-equity policy"):
        balance_sheet_job.refresh(conn, date(2026, 11, 30), "test")


def test_launch_return_reduces_expense_on_receipt_without_creating_asset():
    assert monthly("2026-06-24")["value"] == "0"
    assert monthly("2026-06-25")["value"] == "-10"
    assert monthly("2026-06-30")["value"] == "-860000"
    assert len(monthly("2026-06-30")["event_ids"]) == 2


def test_savings_perimeter_includes_non_cash_eth_and_missing_chains():
    config = load()
    assert len(config["savings"]) == 9
    for v in config["savings"]:
        assert config["wallets"][v["chain"]][v["address"]]["role"] == "savings_idle"
        assert v["asset"] in config["tokens"][v["chain"]]
    eth = next(v for v in config["savings"] if v["venue"] == "S58")
    assert eth["noncash"] and not config["tokens"]["ethereum"][eth["asset"]]["cash"]


def test_cash_award_month_does_not_invent_an_intramonth_payment_date():
    p = [dict(key="2026-07", actual_cutoff="2026-07-10")]
    lines = {
        k: dict(values={"2026-07": metric("0")})
        for k in ("token-incentives", "contributor-spk", "buybacks")
    }
    assert equity("2026-07", p, lines)["token_awards"]["status"] == "partial"


def test_bridge_subtotal_cannot_be_a_negative_balancing_plug():
    from settle.revenue.spark_bridge_stocks import validate as validate_bridge
    from settle.revenue.verification import digest

    row = dict(
        cutoff="2026-09-30",
        status="partial",
        routes={"cctp_v1": dict(value="-1", claims={"nonce": "-1"})},
        known_value="-1",
    )
    row["evidence_hash"] = digest(row)
    with pytest.raises(ValueError, match="total differs"):
        validate_bridge(row, "2026-09-30")


def test_bridge_ignores_external_recipient_or_fake_messenger():
    from types import SimpleNamespace

    from settle.domain.config import load_prime_by_id
    from settle.domain.primes import Chain
    from settle.revenue.spark_bridge_stocks import CCTP_V1, owned_burn

    prime = load_prime_by_id("spark")
    words = [1000000, int(prime.alm[Chain.BASE].hex, 16), 6, int(CCTP_V1["base"][1], 16), 0]
    row = SimpleNamespace(
        address=CCTP_V1["ethereum"][1], data="0x" + "".join(f"{w:064x}" for w in words)
    )
    assert owned_burn(Chain.ETHEREUM, row, prime)
    words[1] = 123
    row.data = "0x" + "".join(f"{w:064x}" for w in words)
    assert not owned_burn(Chain.ETHEREUM, row, prime)
    row.address = "0x" + "1" * 40
    assert not owned_burn(Chain.ETHEREUM, row, prime)


def test_missing_cash_award_month_is_partial_instead_of_crashing_the_balance_sheet():
    periods = [dict(key="2026-07", actual_cutoff=None)]
    lines = {
        k: dict(values={"2026-07": metric("0")})
        for k in ("token-incentives", "contributor-spk", "buybacks")
    }
    result = equity("2026-07", periods, lines)
    assert result["token_awards"]["status"] == "partial"
    assert "2026-07:cash-awards" in result["token_awards"]["missing_components"]


def test_restatement_preserves_the_previous_selected_opening():
    from settle.revenue.spark_opening_equity import V3, V4

    assert equity("2026-01", [], {}, V3)["opening_earnings"]["value"] == "-61828587.67"
    assert equity("2026-01", [], {}, V4)["opening_earnings"]["value"] == "-69135319.80"
    assert "opening_capital.operating_wallets" not in equity("2026-01", [], {}, V4)
    assert V4["token_awards"] == "86204946.18"
    assert sum(D(V4[k]) - D(V3[k]) for k in ("opening_earnings", "token_awards")) == D("-2714525.62")


def test_v5_restates_the_opening_to_the_sheet_of_22_december():
    """accounting-reference 505f039, Spark balance sheet at 31 Dec 2025."""
    from settle.revenue.spark_opening_equity import V4

    assert POLICY["opening_parts"] == {"operating_wallets": "1992053.16", "allocation_system": "-1341568.07"}
    assert POLICY["opening_capital"] == "650485.09"
    assert POLICY["opening_earnings"] == "-68392290.84"
    assert POLICY["token_awards"] == "86400197.07"
    moved = sum(D(POLICY[k]) - D(V4[k]) for k in ("opening_capital", "opening_earnings", "token_awards"))
    assert moved == D("-39739.66")
    assert D("25000000") + sum(D(POLICY[k]) for k in ("opening_capital", "opening_earnings", "token_awards")) == D("43658391.32")
    parts = equity("2026-01", [], {})
    assert parts["opening_capital.allocation_system"]["value"] == "-1341568.07"
    assert parts["opening_capital.operating_wallets"]["quality"] == "estimate"


def test_opening_equity_replay_carries_the_current_policies(monkeypatch):
    from datetime import date

    from settle.revenue import balance_sheet_job as job
    from settle.revenue.spark_opening_equity import V4
    from settle.revenue.spark_payables import POLICY as payables, V1

    retained = {"cutoff": "2026-03-31", "opening_equity": V4, "operating_payables": V1, "errors": {}}
    published = []
    monkeypatch.setattr(
        job, "year_rows", lambda conn, year, as_of: [
            {"cutoff": "2026-03-31", "revision_id": "a" * 64, "document": retained}
        ]
    )
    monkeypatch.setattr(job, "publish", lambda conn, doc, code: published.append(doc) or "b" * 64)
    revision, document = job.replay_closing_evidence(None, date(2026, 3, 31), "code", "opening_equity")
    assert revision == "b" * 64
    assert document["opening_equity"] == POLICY and document["operating_payables"] == payables
    assert document["cutoff"] == "2026-03-31" and "proof_hash" in document
    # Replaying a document already on the current policies publishes nothing new.
    monkeypatch.setattr(
        job, "year_rows", lambda conn, year, as_of: [
            {"cutoff": "2026-03-31", "revision_id": "c" * 64, "document": document}
        ]
    )
    assert job.replay_closing_evidence(None, date(2026, 3, 31), "code", "opening_equity")[0] == "c" * 64
    assert len(published) == 1
