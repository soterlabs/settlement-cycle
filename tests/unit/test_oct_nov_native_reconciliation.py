"""October–November 2026 cash classification and the pending MSC #15 accruals."""

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from importlib.resources import files

import pytest

from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue import msc_gross_ledger
from settle.revenue.cash_flow.accounting_bridge import sky_obligation
from settle.revenue.cash_flow.model import amount
from settle.revenue.cash_flow.receivable import earned_entitlement
from settle.revenue.entity import grove_venue_cash as cash
from settle.revenue.entity.transaction_scan import POLICY
from settle.revenue.verification import digest

OWNER = cash.agora.HOLDER


def transfer(index, token, sender, receiver, amount, timestamp=None):
    return dict(
        id=f"event:{index}",
        chain="ethereum",
        block=1,
        log_index=index,
        timestamp=10 + index if timestamp is None else timestamp,
        address=token,
        sender=sender,
        receiver=receiver,
        topic0=TRANSFER_TOPIC0,
        topic3=None,
        data=f"0x{amount * 10**6:064x}",
    )


def scan(events):
    report = dict(
        schema_version=POLICY,
        chains={"ethereum": {"status": "available"}},
        summary={"financial_postings": 0},
        events=events,
        candidates=[],
    )
    return dict(report, evidence_hash=digest(report))


def test_post_rotation_agora_subscription_and_redemption_pair_exactly():
    events = [
        transfer(1, cash.USDC, OWNER, cash.AGORA_MINT_2026_11, 10),
        transfer(2, cash.AUSD, cash.AGORA_DELIVERER_2026_11, OWNER, 10),
        transfer(3, cash.AUSD, OWNER, cash.AGORA_REDEEM_2026_11, 25),
        transfer(4, cash.USDC, cash.AGORA_PAYER_2026_11, OWNER, 25),
    ]
    assert cash.match_agora(scan(events)) == {
        "event:1": {"amount": "-10", "position_events": ["event:2"]},
        "event:4": {"amount": "25", "position_events": ["event:3"]},
    }


def test_agora_address_generations_never_pair_with_each_other():
    events = [
        transfer(1, cash.USDC, OWNER, cash.agora.WALLET, 10),
        transfer(2, cash.AUSD, cash.AGORA_DELIVERER_2026_11, OWNER, 10),
        transfer(3, cash.USDC, OWNER, cash.AGORA_MINT_2026_11, 20),
        transfer(4, cash.AUSD, "0xbe009e220f0c8fc5749ac4632a3e51706f1dca4f", OWNER, 20),
    ]
    assert cash.match_agora(scan(events)) == {}


def test_reporting_issuer_payouts_are_pinned_and_do_not_replace_settlement_groups():
    for tx, (block, value, label) in cash.REPORTING_ISSUER_PAYOUTS.items():
        assert cash.ISSUER_PAYOUTS[tx] == (block, value, label)
    # A subscription leaves cash; a redemption brings it back.
    assert cash.REPORTING_ISSUER_PAYOUTS[
        "0x9910feaa5bc3e335dd1dd3227300953c449b7bf67a1460fcafa0991c02a50e19"
    ][1] == D("-1230727.060456")
    apollo = [v for _, v, label in cash.REPORTING_ISSUER_PAYOUTS.values() if label.startswith("Apollo")]
    assert sum(apollo) == D("5365945.37")


def test_matched_post_rotation_cash_is_an_allocation_change():
    event = dict(
        id="event:4", chain="ethereum", line_id="unclassified", token=cash.USDC,
        amount_usd="25", tx_hash="0x" + "4" * 64, block=1,
        **{"from": cash.AGORA_PAYER_2026_11, "to": OWNER},
    )
    proof = {"amount": "25", "position_events": ["event:3"]}
    cash.classify([event], {}, {"venues": []}, lambda *a: False, {"event:4": proof})
    assert event["line_id"] == "allocation-changes"


def test_reviewed_october_november_records_net_to_the_reviewed_totals():
    payments = json.loads(files("settle.revenue.entity").joinpath("grove-payments.json").read_text())
    keys = [(r["Tx hash"].lower(), r["Log index"]) for r in payments["records"] if r["Log index"]]
    assert len(keys) == len(set(keys))
    totals = defaultdict(D)
    for r in payments["records"]:
        if r["Cast date"][:7] in {"2026-10", "2026-11"} and r.get("reporting_classification"):
            totals[r["Cast date"][:7], r["reporting_classification"]] += D(r.get("Amount") or r["USDS"])
        assert r.get("Chain", "ethereum") in {"ethereum", "monad"}
    # FalconX's working wallet is outside the cluster (D-306): what it paid out in October
    # (218,382.27) is not Grove's cash paid, and the 100,000 sent to its relay on 13 Nov is
    # held at the desk (D-307), not an expense.
    assert totals["2026-10", "operating_expenses_paid"] == D("-429639")
    assert totals["2026-10", "partner_revenue_share_collection"] == D("2057003")
    assert totals["2026-10", "external_operating_receipt"] == D("1484740.589999")
    assert totals["2026-11", "operating_expenses_paid"] == D("-448272")
    assert totals["2026-11", "desk_receivable"] == D("-100000")
    falconx = "0x94b398acb2fce988871218221ea6a4a2b26cccbc"
    assert not [r for r in payments["records"] if r.get("Sending wallet", "").lower() == falconx]


def test_pending_msc_cycle_feeds_only_its_earning_month_accruals():
    receivable = earned_entitlement(date(2026, 11, 30))
    assert amount(receivable) == D("2042585")
    assert receivable["basis"] == msc_gross_ledger.PENDING_BASIS
    assert receivable["quality"] == "estimate"
    payable = sky_obligation(date(2026, 11, 30))
    assert amount(payable) == D("11301039")
    assert payable["quality"] == "estimate"
    # Recognized at the earning month end only; nothing after it.
    assert amount(sky_obligation(date(2026, 11, 15))) is None
    assert amount(sky_obligation(date(2026, 12, 31))) is None
    # The executed ledger still covers October unchanged.
    assert earned_entitlement(date(2026, 10, 31))["basis"] == "approved_msc_earned_month_v2"
    # The proof-backed gross ledger never projects a pending cycle.
    assert msc_gross_ledger.project(date(2026, 11, 30), {})["status"] == "unavailable"


def test_pending_cycle_must_leave_once_it_joins_the_executed_ledger(monkeypatch):
    executed = msc_gross_ledger.manifest("v2")
    executed["records"].append(dict(executed["records"][-1], cycle=15))
    monkeypatch.setattr(msc_gross_ledger, "manifest", lambda version="v2": executed)
    with pytest.raises(ValueError, match="overlaps"):
        msc_gross_ledger.pending()


def test_executed_msc_14_splits_the_november_subproxy_mint():
    from settle.revenue.cash_flow.receivable import entitlement
    records = json.loads(
        files("settle.revenue.cash_flow").joinpath("settlements.json").read_text())["records"]
    (cycle,) = [r for r in records if r["cycle"] == 14]
    assert (cycle["execution_date"], cycle["expected_send_usds"]) == ("2026-11-23", "4188099")
    assert D(cycle["expected_send_usds"]) - D(cycle["demand_usds"]) == 3287879
    # Like cycle 13, the supply correction and rounding true up in the execution month.
    assert entitlement(date(2026, 11, 30))["known_value"] == str(249142 - 1)


def test_reviewed_deposit_and_offchain_records_are_exact_november_events():
    from settle.revenue.cash_flow.reviewed import investment_deposits, offchain_funds
    deposits = investment_deposits()
    assert sum(D(r["amount_usd"]) for r in deposits) == -3000000
    assert {r["to"] for r in deposits} == {"0x856b110ac7924468be69d1eef378e74f1d593717"}
    # D-259: the Sheet books November's 90,000 from Coinbase Prime as an unidentified receipt.
    received = [r for r in offchain_funds() if r["from"] == "0xcd531ae9efcce479654c4926dec5f6209531ca7b"]
    assert received == []
    for record in deposits + offchain_funds():
        assert sum(D(p["amount_usd"]) for p in record["parts"]) == D(record["amount_usd"])


def test_reviewed_deposits_reject_inflows_and_other_lines(monkeypatch):
    from settle.revenue.cash_flow import reviewed
    bad = {"records": [{"amount_usd": "5", "forwarded_by": "0x1",
                        "parts": [{"line_id": "investments", "amount_usd": "5"}]}]}

    class Fake:
        def joinpath(self, _):
            return self

        def read_text(self):
            return json.dumps(bad)

    monkeypatch.setattr(reviewed, "files", lambda _: Fake())
    with pytest.raises(ValueError, match="investment deposit"):
        reviewed.investment_deposits()


def test_reviewed_cctp_v2_claims_are_only_messages_spanning_the_cutoff():
    from settle.revenue.spark_bridge_stocks import reviewed_cctp_v2_claims, seal, validate
    claims = reviewed_cctp_v2_claims("2026-11-30")
    assert sum(D(c["amount_usdc"]) for c in claims) == D("281212.93802")
    end = 1796083199
    assert all(c["sent_at"] <= end < c["received_at"] for c in claims)
    assert reviewed_cctp_v2_claims("2026-10-31") == []
    row = seal(dict(cutoff="2026-11-30", status="partial", errors={}, pins={},
                    routes={"cctp_v2_reviewed": dict(value=str(sum(D(c["amount_usdc"]) for c in claims)),
                                                     claims=claims)}))
    assert validate(row, "2026-11-30")["known_value"] == "281212.93802"
    row["routes"]["cctp_v2_reviewed"]["claims"] = claims[:-1]
    with pytest.raises(ValueError):
        validate(seal(row), "2026-11-30")


def test_allocation_yield_kept_reverses_only_the_supplied_issuer_claim():
    from settle.revenue.cash_flow.accounting_bridge import allocation_yield_kept
    from settle.revenue.cash_flow.model import metric
    cells = {"statement.interest": metric(100), "investment.anchorage": metric(10),
             "fees.curator": metric(5), "fees.sparklend": metric(3),
             "fees.sparklend.nonstable": metric(2)}

    def source(key):
        return cells.get(key, metric(0))

    result = allocation_yield_kept(source, set(cells), metric(-7))
    assert amount(result) == -100 + 10 - 5 - 3 + 2 + 7
    missing = allocation_yield_kept(lambda key: metric() if key == "statement.interest" else metric(0),
                                    set(), metric(0))
    assert missing["status"] == "unavailable"


def test_spark_november_balance_carries_pending_msc_15_only():
    from scripts.stage_oct_nov_native_reconciliation import spark_pending_msc

    cells = spark_pending_msc("2026-11")
    assert D(cells["msc_receivable"]["value"]) == D("2042585")
    assert D(cells["msc_payable"]["value"]) == D("11301039")
    assert {c["basis"] for c in cells.values()} == {msc_gross_ledger.PENDING_BASIS}
    # October stays on the executed gross ledger.
    with pytest.raises(ValueError, match="No approved pending MSC"):
        spark_pending_msc("2026-10")


def test_spark_galaxy_deposit_is_an_other_asset_through_november_only():
    from scripts.stage_oct_nov_native_reconciliation import (
        DEPOSIT_ROW, spark_investment_deposits,
    )

    months = ["2026-10", "2026-11", "2026-12"]
    cell = {"value": "4000000", "unit": "USD", "status": "available"}
    report = {
        "periods": [dict(key=m, state="complete", sources={"stocks": "stocks:" + m}) for m in months],
        "lines": [
            dict(id="investment.arkis_safe", depth=1, kind=None, values={m: dict(cell) for m in months}),
            dict(id="total_assets", components=[{"id": "investment.arkis_safe", "sign": 1}]),
        ],
    }
    spark_investment_deposits(report)
    row = report["lines"][1]
    assert row["id"] == DEPOSIT_ROW and row["parent"] == "assets"
    assert row["values"]["2026-10"]["value"] == "0"
    assert D(row["values"]["2026-11"]["value"]) == D("3000000")
    assert row["values"]["2026-11"]["quality"] == "supported"
    assert row["values"]["2026-12"]["status"] == "unavailable"
    assert {"id": DEPOSIT_ROW, "sign": 1} in report["lines"][2]["components"]
    with pytest.raises(ValueError, match="already on the balance sheet"):
        spark_investment_deposits(report)
