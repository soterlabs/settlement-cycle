"""One initial measurement, then independently earned and paid claims."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.revenue.entity import measured_debt
from settle.revenue.entity.keel_ledger import balance, opening
from settle.revenue.entity.project import known
from tests.unit.test_entity_reporting import config, evidence, find


def test_urn_art_not_total_ilk_art_controls_measured_legacy_test_debt(monkeypatch):
    c = config()
    c["debt_measurement"] = dict(
        method="vat_urn_art_times_ilk_rate",
        vat="0x" + "1" * 40,
        vault="0x" + "2" * 40,
        ilk_bytes32="0x" + "3" * 64,
    )
    art, rate = 3 * 10**18, 101 * 10**25
    urn = "0x" + f"{0:064x}{art:064x}"
    ilks = "0x" + f"{999 * 10**18:064x}{rate:064x}" + "0" * 192
    calls = []

    def read(chain, vat, data, block):
        calls.append((data, block))
        return urn if data.startswith("0x2424be5c") else ilks

    monkeypatch.setattr(measured_debt.rpc, "eth_call", read)
    result = measured_debt.collect(c, evidence(c))
    assert D(result["value"]) == D("3.03")
    assert all(block == 20 for _, block in calls)
    assert result["recognition"] == "closing_balance"
    monkeypatch.setattr(measured_debt.rpc, "eth_call", lambda *a: "0x")
    with pytest.raises(ValueError, match="Malformed"):
        measured_debt.collect(c, evidence(c))


def test_initial_net_asset_measurement_is_once_and_never_uses_a_target_statement():
    c = config()
    c["opening_measurement"] = dict(method="prelaunch_cash_less_measured_debt", cutoff="2026-10-31")
    result = opening(c, evidence(c), known("3"))
    assert result["value"] == "112"  # Independently measured fixture cash 115 less debt 3.
    assert result["quality"] == "estimate"
    unknown = opening(c, evidence(c), known(reason="Missing debt"))
    assert unknown["value"] is None
    assert D(unknown["known_value"]) == 115
    c["opening_measurement"]["cutoff"] = "2026-09-30"
    with pytest.raises(ValueError, match="date/method"):
        opening(c, evidence(c), known("3"))


def test_claim_rollforward_does_not_plug_a_short_settlement_payment():
    from settle.revenue.entity.build import row

    c = dict(opening_cutoff="2026-02-28", revision="test")
    rows = [
        row(k, k, known(v))
        for k, v in [
            ("equity.retained", "999"),
            ("assets.other", "999"),
            ("liabilities.other", "999"),
        ]
    ]
    income = {"2026-03": [row("statement.demand", "Demand", known("100"))]}
    native = {
        "2026-02": dict(opening_equity=known("8")),
        "2026-03": dict(cash_ledger=dict(received=known("99"))),
    }
    result = balance(rows, income, native, date(2026, 3, 31), c)
    assert find(result, "equity.retained")["value"] == "8"
    assert find(result, "assets.sky_receivable")["value"] == "1"
    assert find(result, "liabilities.other")["value"] == "0"
    assert find(rows, "equity.retained")["value"] == "999"


def test_keel_formal_capital_comes_from_confirmed_receipts_not_initial_cash():
    from settle.revenue.entity.capital import collect
    from settle.revenue.entity.config import load

    c = load("keel")
    before = collect(c, date(2026, 2, 28))
    after = collect(c, date(2026, 3, 31))
    assert before["status"] == "available" and before["value"] == "0"
    assert after["status"] == "available" and D(after["value"]) > 0
    assert len(after["capital_receipt_proofs"]) == 1
    without_policy = {k: v for k, v in c.items() if k != "capital_measurement"}
    assert collect(without_policy, date(2026, 3, 31))["status"] == "partial"
