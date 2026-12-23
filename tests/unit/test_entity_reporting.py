"""Entity accounting tests exercise sources, perimeter, arithmetic and selections."""

from copy import deepcopy
from datetime import date

import pytest

from settle.revenue.cash_flow.collector import TRANSFER
from settle.revenue.entity.build import cash_rows, income_rows, row, subtotal
from settle.revenue.entity.config import load
from settle.revenue.entity.project import annual, decode, known, validate_month
from settle.revenue.verification import digest

OWNER = "0x" + "1" * 40
OTHER = "0x" + "2" * 40
TOKEN = "0x" + "3" * 40
CONVERTER = "0x" + "4" * 40
BUFFER = "0x" + "5" * 40


def config():
    c = load("grove")
    c.pop("capture_revision", None)
    c.pop("contributor_grant", None)
    c.update(
        wallets={"ethereum": {OWNER: {"role": "wallet", "label": "Test"}}},
        tokens={"ethereum": {TOKEN: {"symbol": "USDS", "decimals": 0, "cash": True}}},
        routing_contracts={"ethereum": [CONVERTER]},
        borrowing_buffers={"ethereum": [BUFFER]},
        investment_contracts={},
    )
    c["revision"] = digest(c)
    return c


def event(n, sender, recipient, value):
    return dict(
        chain="ethereum",
        block=10,
        log_index=n,
        timestamp=1790812801,
        tx_hash="0x" + "a" * 64,
        address=TOKEN,
        topic0=TRANSFER,
        topic1="0x" + sender[2:].zfill(64),
        topic2="0x" + recipient[2:].zfill(64),
        topic3=None,
        data="0x" + hex(value)[2:].zfill(64),
    )


def evidence(c, events=()):
    return dict(
        cutoff="2026-10-31",
        configuration_revision=c["revision"],
        chains={
            "ethereum": dict(
                chain="ethereum",
                status="available",
                pins={
                    "opening": {"block": 1, "before_genesis": False},
                    "closing": {"block": 20, "before_genesis": False},
                },
                events=list(events),
                savings_events=[],
                balances=[dict(token=TOKEN, owner=OWNER, opening="100", closing="115")],
            )
        },
    )


def income():
    return [
        row("statement.net_income", "Income", known("75")),
        row("statement.net_revenue", "Revenue", known("100")),
        row("statement.noninterest_expense", "Expense", known("25")),
    ]


def find(rows, key):
    return next(r["metric"] for r in rows if r["id"] == key)


def test_unknown_receipts_do_not_create_income_or_reconciled_zero():
    c = config()
    rows, events, coverage = cash_rows(
        evidence(c, [event(1, OTHER, OWNER, 15)]), income(), c, {"records": []}
    )
    assert find(rows, "net-income")["applicability"] == "not_applicable"
    assert find(rows, "net-cash-change")["known_value"] == "0"
    assert find(rows, "reconciliation-gap")["known_value"] == "15"
    assert events[0]["line_id"] == "unclassified"
    assert coverage["unclassified_events"] == 1


def test_issuer_allocation_receipts_and_balances_are_not_cash():
    c = config()
    issuer = "0x" + "6" * 40
    c["tokens"]["ethereum"][issuer] = dict(symbol="RLUSD", decimals=0, cash=False)
    e = event(2, OTHER, OWNER, 500)
    e["address"] = issuer
    proof = evidence(c, [e])
    proof["chains"]["ethereum"]["balances"].append(
        dict(token=issuer, owner=OWNER, opening="1000", closing="1500")
    )
    rows, events, coverage = cash_rows(proof, income(), c, {"records": []})
    assert find(rows, "opening-cash")["value"] == "100"
    assert find(rows, "measured-cash")["value"] == "115"
    assert events[0]["line_id"] == "noncash-holding"
    assert events[0]["amount_usd"] == "0"
    assert "excluded from cash" in events[0]["reason"]
    assert not coverage["unclassified_events"]


def test_atomic_conversion_requires_both_legs_and_exact_conservation():
    c = config()
    _rows, events, _ = cash_rows(
        evidence(c, [event(1, OWNER, CONVERTER, 10), event(2, CONVERTER, OWNER, 10)]),
        income(),
        c,
        {"records": []},
    )
    assert {e["line_id"] for e in events} == {"internal-routing"}
    _, events, _ = cash_rows(
        evidence(c, [event(1, OWNER, CONVERTER, 10), event(2, CONVERTER, OWNER, 9)]),
        income(),
        c,
        {"records": []},
    )
    assert {e["line_id"] for e in events} == {"unclassified"}


def test_grove_borrowing_requires_the_matching_vault_draw():
    from settle.revenue.entity.grove_sky_cash import OPERATIONS, USDS, VAULTS

    c = config()
    buffer, vault = next(iter(VAULTS.items()))
    units = 15 * 10**18
    transfer = event(1, buffer, OWNER, units)
    transfer["address"] = USDS
    c["tokens"]["ethereum"] = {USDS: dict(symbol="USDS", decimals=18, cash=True)}
    c["borrowing_buffers"]["ethereum"] = [buffer]
    unproven = {**transfer, "log_index": 3, "data": hex(2 * 10**18)}
    proof = evidence(c, [transfer, unproven])
    proof["chains"]["ethereum"]["balances"][0]["token"] = USDS
    proof["grove_sky_cash"] = {
        transfer["tx_hash"]: [
            dict(
                address=USDS,
                topics=[TRANSFER, transfer["topic1"], transfer["topic2"]],
                logIndex="0x1",
                data=transfer["data"],
            ),
            dict(
                address=vault,
                topics=[next(topic for topic, sign in OPERATIONS.items() if sign == 1), transfer["topic2"]],
                logIndex="0x2",
                data=hex(units),
            ),
            dict(
                address=USDS,
                topics=[TRANSFER, unproven["topic1"], unproven["topic2"]],
                logIndex="0x3",
                data=unproven["data"],
            ),
        ]
    }
    rows, events, _ = cash_rows(proof, income(), c, {"records": []})
    assert find(rows, "usds-drawn")["known_value"] == "15"
    assert find(rows, "net-income")["applicability"] == "not_applicable"
    assert [event["line_id"] for event in events] == ["usds-drawn", "unclassified"]


def test_settlement_match_requires_transaction_log_recipient_amount_and_token():
    c = config()
    e = event(1, OTHER, OWNER, 15)
    p = {
        "records": [
            {
                "Tx hash": e["tx_hash"],
                "Log index": "1",
                "Receiving wallet": OWNER,
                "USDS": "15",
                "Kind": "settlement cycle",
            }
        ]
    }
    rows, _, _ = cash_rows(evidence(c, [e]), income(), c, p)
    assert find(rows, "sky-demand-receipts")["value"] == "15"
    p["records"][0]["USDS"] = "16"
    _, events, _ = cash_rows(evidence(c, [e]), income(), c, p)
    assert events[0]["line_id"] == "unclassified"


def test_duplicate_evidence_and_wrong_config_rejected():
    c = config()
    e = event(1, OTHER, OWNER, 15)
    with pytest.raises(ValueError):
        cash_rows(evidence(c, [e, e]), income(), c, {"records": []})
    source = evidence(c)
    source["configuration_revision"] = "a" * 64
    with pytest.raises(ValueError):
        cash_rows(source, income(), c, {"records": []})


def test_income_excludes_principal_and_does_not_prorate_monthly_expense_budget():
    base = {
        "lines": [
            {"id": "statement.net_revenue", "label": "Revenue", "values": {"2026-10": known("100")}}
        ]
    }
    rows, ref = income_rows(base, date(2026, 10, 31), config(), None)
    assert find(rows, "statement.net_income")["known_value"] == "100"
    assert find(rows, "expenses.total")["value"] is None
    assert ref is None


def test_annual_requires_exact_month_end_and_preserves_absent_historical_selection():
    c = config()
    document = dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff="2026-10-31",
        policy_version=c["policy"],
        configuration_revision=c["revision"],
        income=income(),
        cash=income(),
        balance=income(),
        events=[],
        event_digest=digest([]),
        cash_evidence=evidence(c),
        coverage={},
    )
    record = dict(
        prime="grove",
        cutoff="2026-10-31",
        policy_version=c["policy"],
        document=document,
        document_hash=digest(document),
        revision_id="a" * 64,
        publication_order=1,
        computed_at="2026-11-01T00:00:00Z",
        code_version="test",
    )
    result = annual("grove", 2026, date(2026, 10, 31), [record], "cash")
    selected = decode(result["selection"], "grove", 2026, "cash")
    assert selected["revisions"][9] == "a" * 64 and selected["revisions"][0] is None
    with pytest.raises(ValueError):
        decode(result["selection"], "grove", 2026, "balance")
    record["cutoff"] = "2026-10-30"
    with pytest.raises(LookupError):
        annual("grove", 2026, date(2026, 10, 31), [record], "cash")


def test_validation_rejects_mutated_subtotal_and_evidence():
    rows = [row("a", "A", known("3")), row("b", "B", known("4"))]
    subtotal(rows, "c", "C", [("a", 1), ("b", -1)])
    doc = dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff="2026-10-31",
        policy_version="grove-entity.events.v1",
        income=rows,
        cash=rows,
        balance=rows,
        events=[],
        event_digest=digest([]),
    )
    validate_month(doc)
    doc = deepcopy(doc)
    doc["cash"][-1]["metric"]["value"] = "999"
    with pytest.raises(ValueError):
        validate_month(doc)


def test_cash_classification_is_deterministic_for_reordered_event_inputs():
    c = config()
    moves = [event(2, CONVERTER, OWNER, 10), event(1, OWNER, CONVERTER, 10)]
    first = cash_rows(evidence(c, moves), income(), c, {"records": []})
    second = cash_rows(evidence(c, list(reversed(moves))), income(), c, {"records": []})
    assert first == second


def test_income_source_cutoff_does_not_inherit_the_cash_publication_date():
    c = config()
    doc = dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff="2026-10-31",
        policy_version=c["policy"],
        configuration_revision=c["revision"],
        income=income(),
        cash=income(),
        balance=income(),
        events=[],
        event_digest=digest([]),
        cash_evidence=evidence(c),
        coverage={},
        source_cutoffs={"income": "2026-10-30", "cash": "2026-10-31", "balance": "2026-10-31"},
    )
    record = dict(
        prime="grove",
        cutoff="2026-10-31",
        policy_version=c["policy"],
        document=doc,
        document_hash=digest(doc),
        revision_id="a" * 64,
        publication_order=1,
        computed_at="2026-11-01T00:00:00Z",
        code_version="test",
    )
    report = annual("grove", 2026, date(2026, 10, 31), [record], "income")
    period = report["periods"][9]
    assert period["actual_cutoff"] == "2026-10-30" and period["stale"]
    assert report["lines"][0]["values"]["2026-10"]["status"] == "partial"
    assert report["source_manifest"]["a" * 64]["cutoff"] == "2026-10-30"


def test_osero_replay_retains_opening_balance_but_excludes_prelaunch_flows():
    from settle.revenue.entity.build import apply_statement_lifecycle, row
    from settle.revenue.entity.config import load
    from settle.revenue.entity.project import known

    document = {
        "cutoff": "2026-06-30",
        "income": [row("statement.net_income", "Net income", known("42"))],
        "cash": [row("net-cash-change", "Net cash change", known("42"), components=[])],
        "balance": [row("assets.total", "Total assets", known("42"))],
    }
    config = load("osero")
    apply_statement_lifecycle(document, config)
    assert document["balance"][0]["metric"]["value"] == "42"
    for family in ("income", "cash"):
        assert document[family][0]["metric"]["applicability"] == "not_applicable"
        assert "components" not in document[family][0]
    document["cutoff"] = "2026-07-31"
    document["cash"][0]["metric"] = known("7")
    apply_statement_lifecycle(document, config)
    assert document["cash"][0]["metric"]["value"] == "7"


def test_partner_receivable_collection_is_a_grove_operating_receipt_only():
    c = config()
    e = event(1, OTHER, OWNER, 15)
    payment = {
        "Tx hash": e["tx_hash"],
        "Log index": "1",
        "Receiving wallet": OWNER,
        "Sending wallet": OTHER,
        "Amount": "15",
        "Token": TOKEN,
        "Kind": "other",
        "reporting_classification": "partner_revenue_share_collection",
    }
    rows, events, _ = cash_rows(evidence(c, [e]), income(), c, {"records": [payment]})
    assert events[0]["line_id"] == "partner-revenue-share-receipts"
    assert find(rows, "partner-revenue-share-receipts")["value"] == "15"
    assert find(rows, "external-receipts")["value"] == "0"
    assert find(rows, "net-operating")["value"] == "15"
    assert find(rows, "net-income")["value"] is None


def test_reviewed_centrifuge_cash_updates_sky_direct_financing_only():
    c = config()
    receipt = event(1, OTHER, OWNER, 15)
    payment = {
        "Tx hash": receipt["tx_hash"],
        "Log index": "1",
        "Receiving wallet": OWNER,
        "Sending wallet": OTHER,
        "Amount": "15",
        "Token": TOKEN,
        "Kind": "other",
        "reporting_classification": "sky_direct_cash",
    }
    rows, events, _ = cash_rows(evidence(c, [receipt]), income(), c, {"records": [payment]})
    assert events[0]["line_id"] == "sky-direct-cash"
    assert find(rows, "usds-drawn.gross")["value"] == "0"
    assert find(rows, "usds-drawn")["value"] == "15"
    assert find(rows, "external-receipts")["value"] == "0"


def test_cash_sent_to_a_trading_desk_is_a_purchase_of_investments():
    # D-307: held at the desk in Other receivables until it comes back or is expensed (row 22).
    c = config()
    e = event(1, OWNER, OTHER, 100000)
    payment = {
        "Tx hash": e["tx_hash"],
        "Log index": "1",
        "Receiving wallet": OTHER,
        "Sending wallet": OWNER,
        "Amount": "-100000",
        "Token": TOKEN,
        "Kind": "other",
        "reporting_classification": "desk_receivable",
    }
    rows, events, _ = cash_rows(evidence(c, [e]), income(), c, {"records": [payment]})
    assert events[0]["line_id"] == "investments"
    assert find(rows, "investments")["value"] == "-100000"
    assert find(rows, "expenses-paid")["value"] == "0"
    assert find(rows, "net-operating")["value"] == "0"


def test_balance_rows_first_published_later_stay_under_their_parent():
    c = config()

    def record(cutoff, balance, revision):
        document = dict(
            schema_version="entity-month.v1",
            prime="grove",
            cutoff=cutoff,
            policy_version=c["policy"],
            configuration_revision=c["revision"],
            income=income(),
            cash=income(),
            balance=balance,
            events=[],
            event_digest=digest([]),
            cash_evidence={**evidence(c), "cutoff": cutoff},
            coverage={},
        )
        return dict(
            prime="grove",
            cutoff=cutoff,
            policy_version=c["policy"],
            document=document,
            document_hash=digest(document),
            revision_id=revision * 64,
            publication_order=1,
            computed_at=cutoff + "T00:00:00Z",
            code_version="test",
        )

    september = [
        row("assets.total", "Total assets", known("10", recognition="closing_balance")),
        row("liabilities.sky", "Debt to Sky", known("8", recognition="closing_balance")),
        row("balance-gap", "Gap", known("2", recognition="closing_balance")),
    ]
    october = deepcopy(september)
    october.insert(2, row("liabilities.sky.gross", "Gross", known("9", recognition="closing_balance"), parent="liabilities.sky", depth=1))
    october.insert(3, row("liabilities.sky.direct", "Direct", known("1", recognition="closing_balance"), parent="liabilities.sky", depth=1))
    report = annual(
        "grove",
        2026,
        date(2026, 10, 31),
        [record("2026-09-30", september, "a"), record("2026-10-31", october, "b")],
        "balance",
    )
    assert [line["id"] for line in report["lines"]] == [
        "assets.total",
        "liabilities.sky",
        "liabilities.sky.gross",
        "liabilities.sky.direct",
        "balance-gap",
    ]
