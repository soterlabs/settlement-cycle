import json
from copy import deepcopy
from datetime import date
from importlib.resources import files

import pytest

from settle.revenue.entity.build import cash_rows
from settle.revenue.entity.capital import calculate, collect
from settle.revenue.entity.config import load
from tests.unit.test_entity_reporting import OTHER, OWNER, config, event, evidence, find, income


def test_genesis_equity_uses_the_approved_gross_allocation_after_receipt():
    c = load("grove")
    before = collect(c, date(2026, 4, 12))
    assert before["status"] == "partial" and before["known_value"] == "1897653.07"
    result = collect(c, date(2026, 4, 13))
    assert result["value"] == "25000000" and result["status"] == "available"
    assert result["basis"] == "approved_gross_genesis_allocation_with_verified_net_cash_receipt"
    assert len(result["capital_receipt_proofs"]) == 4
    assert collect(c, date(2026, 12, 4)) == result


@pytest.mark.parametrize(
    "bad",
    ["amount", "receiver", "status", "hash", "duplicate", "date", "unproved", "internal", "chain"],
)
def test_capital_proof_tampering_is_rejected(bad):
    c = load("grove")
    root = files("settle.revenue.entity")
    source = json.loads(root.joinpath(c["capital_receipts"]).read_text())
    registry = json.loads(root.joinpath("grove-payments.json").read_text())
    proof = source["receipts"][0]
    if bad == "amount":
        proof["log"]["data"] = "0x" + hex(20797277 * 10**18)[2:].zfill(64)
    if bad == "receiver":
        proof["log"]["topics"][2] = "0x" + "0" * 64
    if bad == "status":
        proof["status"] = "0x0"
    if bad == "hash":
        proof["block"]["hash"] = "0x" + "0" * 64
    if bad == "duplicate":
        source["receipts"].append(deepcopy(proof))
    if bad == "date":
        proof["block"]["timestamp"] = "0x0"
    if bad == "unproved":
        source["receipts"] = []
    if bad == "chain":
        source["chain_id"] = 11155111
    if bad == "internal":
        proof["log"]["topics"][1] = proof["log"]["topics"][2]
    with pytest.raises(ValueError):
        calculate(c, date(2026, 12, 4), source, registry)


def test_reviewed_capital_is_financing_and_does_not_change_income():
    c = config()
    e = event(1, OTHER, OWNER, 15)
    p = {
        "records": [
            {
                "Tx hash": e["tx_hash"],
                "Log index": "1",
                "Receiving wallet": OWNER,
                "USDS": "15",
                "Kind": "other",
                "reporting_classification": "contributed_capital",
            }
        ]
    }
    rows, events, _ = cash_rows(evidence(c, [e]), income(), c, p)
    assert events[0]["line_id"] == "sky-contributions"
    assert find(rows, "net-financing")["value"] == "15"
    assert find(rows, "net-income")["applicability"] == "not_applicable"
    assert find(rows, "sky-demand-receipts")["value"] == "0"


def test_balance_sheet_keeps_opening_equity_missing_after_verified_cash_capital():
    from settle.revenue.entity.build import balance_rows, row
    from settle.revenue.entity.project import known

    c = load("grove")
    c.pop("opening_earnings")  # Verified contributed capital does not supply retained earnings.
    c["venues"] = []
    rows = balance_rows(
        None,
        {},
        date(2026, 4, 30),
        [row("measured-cash", "Cash", known("100"))],
        c,
        known("0"),
        known("10"),
        {},
        collect(c, date(2026, 4, 30)),
    )
    assert find(rows, "equity.capital")["value"] == "25000000"
    assert find(rows, "equity.retained")["status"] == "unavailable"
    assert find(rows, "equity.total")["status"] == "partial"


@pytest.mark.parametrize("bad", ["[]", "null", "1", '"x"'])
def test_non_object_report_selections_are_client_errors(bad):
    import base64

    from fastapi.testclient import TestClient

    from settle.api.app import create_app

    class Reader:
        def entity_year(self, *args, **kwargs):
            raise AssertionError("Malformed selection must not query storage")

    token = base64.urlsafe_b64encode(bad.encode()).decode().rstrip("=")
    with TestClient(create_app(reader=Reader())) as client:
        r = client.get(
            "/v3/reporting/statements", params={"prime": "grove", "year": 2026, "revision": token}
        )
        assert r.status_code == 422


def test_unrelated_fee_histories_are_not_loaded_for_scoped_entity(tmp_path, monkeypatch):
    from settle.revenue.cash_flow import fee_evidence

    def forbidden(*args, **kwargs):
        raise AssertionError("An unrelated vault must not load cache or provider history")

    monkeypatch.setattr(fee_evidence, "read_capture", forbidden)
    monkeypatch.setattr(fee_evidence, "durable_capture", forbidden)
    monkeypatch.setattr(fee_evidence.hypersync, "query_logs", forbidden)
    assert (
        fee_evidence.collect(
            "base", 100, "2026-04-30", load("grove"), tmp_path, vaults=["0x" + "0" * 40]
        )
        == []
    )
