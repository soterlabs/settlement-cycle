from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from settle.api import revenue
from settle.api.app import create_app
from settle.monitoring.checks import SECTIONS, evaluate, validate_evidence
from settle.monitoring.collect import wallet_scope
from settle.revenue.verification import PRIMES, digest


def capture():
    return {
        "wallets": {"ethereum": ["wallet"]},
        "complete": True,
        "events": [{"event_id": "event", "amount_raw": "100"}],
        "cash": [
            {
                "identity": "cash",
                "opening_raw": "40",
                "closing_raw": "140",
                "net_transfers_raw": "100",
            }
        ],
    }


def evidence():
    return {
        "bookings_complete": True,
        "bookings": [
            {
                "event_id": "event",
                "booking_id": "principal",
                "amount_raw": "80",
                "category": "principal",
                "is_income": False,
                "reason": "loan repaid",
            },
            {
                "event_id": "event",
                "booking_id": "interest",
                "amount_raw": "20",
                "category": "income",
                "is_income": True,
                "reason": "interest paid",
            },
        ],
        "idle_balances": [{"identity": "cash", "amount_raw": "140"}],
    }


def test_absent_evidence_cannot_pass_even_when_cash_adds_up():
    result = evaluate(capture(), None)
    assert result["transfers"]["status"] == "exception"
    assert result["cash"]["status"] == "unavailable"
    assert result["cash"]["rows"][0]["balance_status"] == "pass"
    assert result["bookings"]["status"] == "unavailable"
    assert result["positions"]["status"] == result["funding"]["status"] == "unavailable"


def test_principal_interest_split_is_not_duplicate_income():
    result = evaluate(capture(), evidence())
    assert all(result[s]["status"] == "pass" for s in SECTIONS[:3])


@pytest.mark.parametrize("fault", ["overbook", "duplicate", "principal_income", "phantom"])
def test_duplicate_booking_failures(fault):
    doc = evidence()
    if fault == "overbook":
        doc["bookings"][0]["amount_raw"] = "100"
    elif fault == "duplicate":
        doc["bookings"][1]["booking_id"] = "principal"
    elif fault == "principal_income":
        doc["bookings"][0]["is_income"] = True
    else:
        doc["bookings"][0]["event_id"] = "absent"
    assert evaluate(capture(), doc)["bookings"]["status"] == "exception"


def test_stale_idle_and_missing_chain_are_visible():
    doc = evidence()
    doc["idle_balances"][0]["amount_raw"] = "40"
    assert evaluate(capture(), doc)["cash"]["status"] == "exception"
    raw = capture()
    raw["complete"] = False
    assert evaluate(raw, evidence())["transfers"]["status"] == "unavailable"


def test_empty_scan_vs_empty_scope():
    raw = capture()
    raw["events"] = []
    raw["cash"] = []
    result = evaluate(raw, {})
    assert result["cash"]["status"] == "unavailable"
    assert result["bookings"]["status"] == "unavailable"
    raw["wallets"] = {}
    result = evaluate(raw, {})
    assert all(result[s]["status"] == "not_applicable" for s in SECTIONS[:3])
    assert result["funding"]["status"] == "unavailable"


def test_positions_and_funding_signed_adjustments():
    doc = evidence() | {
        "positions_complete": True,
        "funding_complete": True,
        "positions": [
            {
                "id": "venue",
                "opening_usd": "100",
                "deposits_usd": "10",
                "withdrawals_usd": "50",
                "retained_income_usd": "2",
                "valuation_change_usd": "-1",
                "closing_usd": "61",
                "tolerance_usd": "0.01",
            }
        ],
        "funding": [
            {
                "id": "total",
                "total_funding_cost_usd": "8",
                "allocations": [{"venue_id": "v", "cost_usd": "10"}],
                "adjustments": [{"reason": "credit", "amount_usd": "-2"}],
                "tolerance_usd": "0.01",
            }
        ],
    }
    result = evaluate(capture(), doc)
    assert result["positions"]["status"] == result["funding"]["status"] == "pass"
    doc["positions"][0]["closing_usd"] = "62"
    doc["funding"][0]["total_funding_cost_usd"] = "10"
    result = evaluate(capture(), doc)
    assert result["positions"]["status"] == result["funding"]["status"] == "exception"


def test_witness_bound_to_capture_and_no_self_reconciliation():
    raw = capture()
    doc = evidence() | {
        "prime": "grove",
        "cutoff": "2026-11-01",
        "capture_hash": digest(raw),
        "source_revision": "source",
        "policy_version": "policy",
    }
    validate_evidence(doc, "grove", date(2026, 11, 1), raw)
    with pytest.raises(ValueError):
        validate_evidence(doc, "spark", date(2026, 11, 1), raw)
    doc["positions"] = [{"id": "v", "independent_source": "same", "accounting_source": "same"}]
    with pytest.raises(ValueError, match="independent"):
        validate_evidence(doc, "grove", date(2026, 11, 1), raw)


def test_grove_additive_wallet_and_no_subproxy_substitution():
    assert wallet_scope({"addresses": {"ethereum": {"subproxy": "0xtreasury"}}}) == {}
    assert wallet_scope(
        {"addresses": {"ethereum": {"alm": "0xABC"}}, "basin_idle_usds": {"holder": "0xDEF"}}
    ) == {"ethereum": ["0xabc", "0xdef"]}


class Reader:
    def monitoring_bundle(self, prime, cutoff, revision=None):
        doc = {"prime": prime, "cutoff": str(cutoff), "sections": evaluate(capture(), evidence())}
        return {"document": doc, "revision": "a" * 64, "computed_at": "2026-11-02T00:00:00Z"}, {
            "status": "failed"
        }


@pytest.mark.parametrize("prime", PRIMES)
@pytest.mark.parametrize("section", SECTIONS)
def test_all_primes_and_five_sections_are_read_only(prime, section, monkeypatch):
    monkeypatch.setattr(revenue, "today", lambda: date(2026, 12, 1))
    with patch("requests.Session.send", side_effect=AssertionError("No provider calls")):
        response = TestClient(create_app(reader=Reader())).get(
            f"/v1/monitoring/{prime}/at/2026-11-01?section={section}"
        )
    assert response.status_code == 200
    assert response.json()["latest_attempt"]["status"] == "failed"
    assert response.json()["revision"] == "a" * 64


def test_api_validation_missing_data_and_store_failure(monkeypatch):
    monkeypatch.setattr(revenue, "today", lambda: date(2026, 12, 1))
    c = TestClient(create_app(reader=Reader()))
    assert c.get("/v1/monitoring/wrong/at/2026-11-01?section=cash").status_code == 404
    assert c.get("/v1/monitoring/grove/at/2026-12-01?section=cash").status_code == 422
    assert c.get("/v1/monitoring/grove/at/2026-11-01?section=wrong").status_code == 422
    assert c.get("/v1/monitoring/grove/at/2026-11-01?section=cash&limit=1001").status_code == 422
    assert c.get("/v1/monitoring/grove/at/2026-11-01?section=cash&revision=bad").status_code == 422
    monkeypatch.setattr(Reader, "monitoring_bundle", lambda *a, **k: (None, None))
    assert c.get("/v1/monitoring/grove/at/2026-11-01?section=cash").status_code == 404

    def fail(*a, **k):
        raise RuntimeError("secret database endpoint")

    monkeypatch.setattr(Reader, "monitoring_bundle", fail)
    response = c.get("/v1/monitoring/grove/at/2026-11-01?section=cash")
    assert response.status_code == 503 and "secret" not in response.text


def test_pagination_verdict_is_not_page_local(monkeypatch):
    monkeypatch.setattr(revenue, "today", lambda: date(2026, 12, 1))

    class Many(Reader):
        def monitoring_bundle(self, *args, **kwargs):
            row, attempt = super().monitoring_bundle(*args, **kwargs)
            section = row["document"]["sections"]["transfers"]
            section.update(
                rows=[{"status": "pass"}, {"status": "exception"}], count=2, status="exception"
            )
            return row, attempt

    response = TestClient(create_app(reader=Many())).get(
        "/v1/monitoring/grove/at/2026-11-01?section=transfers&limit=1"
    )
    body = response.json()
    assert body["status"] == "exception" and body["rows"][0]["status"] == "pass"
    assert body["next_offset"] == 1 and body["count"] == 2


def test_internal_transfer_cannot_be_income_even_when_labeled_income():
    raw = capture()
    raw["events"][0].update(chain="ethereum", **{"from": "wallet", "to": "wallet"})
    assert evaluate(raw, evidence())["bookings"]["status"] == "exception"


def test_no_string_completeness_flags():
    raw = capture()
    doc = evidence() | {
        "prime": "grove",
        "cutoff": "2026-11-01",
        "capture_hash": digest(raw),
        "source_revision": "source",
        "policy_version": "policy",
        "positions_complete": "false",
    }
    with pytest.raises(ValueError, match="boolean"):
        validate_evidence(doc, "grove", date(2026, 11, 1), raw)


def test_missing_witness_clears_completeness():
    result = evaluate(capture(), None)
    assert result["cash"]["complete"] is False
    assert result["bookings"]["complete"] is False


def test_unclassified_booking_cannot_pass():
    doc = evidence()
    doc["bookings"][0]["category"] = "unclassified"
    assert evaluate(capture(), doc)["bookings"]["status"] == "exception"


def test_extra_idle_witness_is_not_ignored():
    doc = evidence()
    doc["idle_balances"].append({"identity": "phantom", "amount_raw": "100"})
    assert evaluate(capture(), doc)["cash"]["status"] == "exception"


@pytest.mark.parametrize("status", ["incomplete", "already_running"])
def test_cli_incomplete_scan_is_unsuccessful(monkeypatch, status):
    from settle.monitoring import worker

    monkeypatch.setattr(
        "sys.argv", ["worker", "--prime", "grove", "--from", "2026-11-01", "--to", "2026-11-01"]
    )
    monkeypatch.setattr(worker, "run_day", lambda *a, **k: {"status": status})
    with pytest.raises(SystemExit) as exc:
        worker.main()
    assert exc.value.code == 1
