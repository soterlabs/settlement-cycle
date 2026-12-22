"""One-time native reclassification of Spark and Grove October–November 2026 cash flows.

Replaces workbook-pinned cells with values derived by the repository's own
classifiers and registries:

* Grove: grove-payments.json records and the post-rotation Agora routes,
  re-run by ``entity.build.cash_rows`` over the stored month evidence.
* Spark: the executed MSC #14 split (settlements.json), D-257 off-chain funds,
  D-278 investment deposits, reviewed CCTP v2 claims in transit at the cutoff,
  and accruals from the approved income statement through ``income_metrics``,
  the D-272 bridge and the MSC earning ledgers.

Balance sheets:

* Grove: re-projected with the October–November month documents rebuilt by
  the entity builder (``GROVE_BALANCE_MONTHS``). Retained earnings are the
  approved September closing plus the approved income statement's net income,
  so the balance sheet ties to the published income statement.
* Spark: November accrued expenses and tokens awarded re-projected from the
  amended cash flow (October reproduces its approved values exactly).

``evidence`` (needs the reporting database) writes the moved-event evidence.
``stage`` checks that evidence against the approved cells, reads the pinned
Grove month documents from the reporting database, and publishes the amended
statements as a new approved release.

Run via ``python -m scripts.stage_oct_nov_native_reconciliation evidence|stage``.
"""

import argparse
import gzip
import json
import os
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from decimal import localcontext
from pathlib import Path

from scripts.approved_dashboard_release import (
    approved,
    candidates,
    digest,
    retained_statements,
    write_release,
)
from settle.revenue.cash_flow.model import CHILDREN, amount, metric, total

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "reconciliation/2026-11/native-oct-nov-reclassification.json"
RELEASE = "a9755ca066b02b4d2c2bbcae2290fa844b22ac9adf531e8d956bfbc344c6a437"
APPROVED_INCOME = "fe265ce8de22674869741b97cc2702f08b8b437bd9f8bbc674ae1726226ee69f"
MONTHS = {"2026-10": date(2026, 10, 31), "2026-11": date(2026, 11, 30)}
# Stored month evidence that the approved Grove cells were projected from.
GROVE_MONTHS = {
    "2026-10": "0d41ce4a48bab57f81bd1813807e7357f32ca335b657daf94a7f85958a1c7d61",
    "2026-11": "64a1c746ce41a5796df279934a10168824f82711b647b3c4dbaa7ecf3c0b717b",
}
# Rebuilt month documents carrying the native Grove balance rows.
GROVE_BALANCE_MONTHS = {
    "2026-10": "dea42cc8740324be2aba212440909cebb0dfecf3d6d1aca301db884261ae917d",
    "2026-11": "00a284a0809fd785f3dcec939cbcba1788043e7a250786b1c18fdcf8de349cc2",
}
# Latest stored Spark November ledger; only its unclassified on-chain events are used.
SPARK_LEDGER = "df73dbc173f4fb4a73c5d9f74212e79111f585205603b364ee4dc42da041f1d6"
SUBPROXY = "0x3300f198988e4c9c63f75df86de36421f06af8c4"
TOLERANCE = D("0.01")
ACCRUALS = (
    "net-income",
    "expenses-booked",
    "token-incentives",
    "earned-not-received",
    "sky-settlement-noncash",
    "allocation-yield-kept",
)


def connect():
    import psycopg
    from dotenv import load_dotenv
    from psycopg.rows import dict_row

    load_dotenv(ROOT / ".env")
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def line_sums(events):
    sums = defaultdict(D)
    for e in events:
        sums[e["line_id"]] += D(e["amount_usd"])
    return sums


def grove_evidence(conn):
    from importlib.resources import files

    from settle.revenue.entity.build import cash_rows
    from settle.revenue.entity.config import load
    from settle.revenue.entity.grove_venue_cash import match_agora

    config = load("grove")
    payments = json.loads(files("settle.revenue.entity").joinpath("grove-payments.json").read_text())
    result = {}
    for month, revision in GROVE_MONTHS.items():
        doc = conn.execute(
            "SELECT document FROM reporting_entity_months WHERE revision_id=%s", (revision,)
        ).fetchone()["document"]
        evidence = deepcopy(doc["cash_evidence"])
        evidence["grove_agora_cash"] = match_agora(doc["transaction_scan"])
        # #380 added the Robinhood ALM after these months were captured. The
        # approved cells come from this capture, so classify it in its own scope.
        scoped = {
            **config,
            "capture_revision": evidence["configuration_revision"],
            "wallets": {ch: config["wallets"][ch] for ch in evidence["chains"]},
        }
        if "indexed_lending_cash" in evidence:
            scoped["revision"] = evidence["indexed_lending_cash"]["configuration_revision"]
        _, events, _ = cash_rows(evidence, doc["income"], scoped, payments, doc["native_positions"])
        before = {e["id"]: e for e in doc["events"]}
        after = {e["id"]: e for e in events}
        if before.keys() != after.keys():
            raise ValueError(f"Grove {month} event identities differ after reclassification")
        moved = [
            dict(
                id=key,
                amount_usd=e["amount_usd"],
                from_line=before[key]["line_id"],
                to_line=e["line_id"],
                reason=e.get("reason"),
            )
            for key, e in sorted(after.items())
            if (before[key]["line_id"], before[key]["amount_usd"]) != (e["line_id"], e["amount_usd"])
        ]
        # Unclassified events may move; a classified one only by a reviewed
        # facility record (the D-278 Galaxy deposit, expenses -> investments).
        if any(
            m["from_line"] != "unclassified"
            and (m["from_line"], m["to_line"]) != ("expenses-paid", "investments")
            for m in moved
        ):
            raise ValueError("Only unclassified Grove events or reviewed deposits may move")
        result[month] = dict(
            stored_revision=revision,
            stored_line_sums={k: str(v) for k, v in sorted(line_sums(doc["events"]).items())},
            moved=moved,
        )
    return result


def spark_moves(events):
    """Apply the new registry records to the stored ledger's unclassified events."""
    from settle.revenue.cash_flow.reviewed import investment_deposits, offchain_funds

    settlements = json.loads(
        (ROOT / "src/settle/revenue/cash_flow/settlements.json").read_text()
    )["records"]
    by_source = {e.get("source_event_id"): e for e in events if e["line_id"] == "unclassified"}
    moved = []
    for record in offchain_funds() + investment_deposits():
        day = datetime.fromtimestamp(record["timestamp"], UTC).date()
        if day.strftime("%Y-%m") != "2026-11":
            continue
        event = by_source.get(f"{record['chain']}:{record['tx_hash']}:{record['log_index']}")
        if event is None or any(
            event[k] != record[k] for k in ("block", "timestamp", "token", "from", "to")
        ) or D(event["amount_usd"]) != D(record["amount_usd"]):
            raise ValueError(f"Reviewed record differs from the stored ledger: {record['tx_hash']}")
        for part in record["parts"]:
            moved.append(dict(id=event["id"], amount_usd=part["amount_usd"],
                              from_line="unclassified", to_line=part["line_id"],
                              reason=part["reason"]))
    for record in settlements:
        if record["execution_date"][:7] != "2026-11":
            continue
        (event,) = [
            e for e in events
            if e["line_id"] == "unclassified" and e["date"] == record["execution_date"]
            and e["to"] == SUBPROXY and e["from"] == "0x" + "0" * 40
            and D(e["amount_usd"]) == D(record["expected_send_usds"])
        ]
        demand = D(record["demand_usds"])
        for line, value in (
            ("sky-demand-receipts", demand),
            ("sky-allocation-receipts", D(record["expected_send_usds"]) - demand),
        ):
            moved.append(dict(id=event["id"], amount_usd=str(value), from_line="unclassified",
                              to_line=line, reason=record["source_url"]))
    return moved


def spark_evidence(conn):
    row = conn.execute(
        "SELECT evidence FROM reporting_cash_flow_publications WHERE revision_id=%s", (SPARK_LEDGER,)
    ).fetchone()
    return {"2026-11": dict(stored_revision=SPARK_LEDGER, moved=spark_moves(row["evidence"]))}


def collect():
    with connect() as conn:
        body = {"grove": grove_evidence(conn), "spark": spark_evidence(conn)}
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {EVIDENCE.relative_to(ROOT)}")


# --- amendment -------------------------------------------------------------


def shift(cell, delta, ref):
    """Add an exact evidence-backed delta, keeping the cell's coverage status."""
    result = deepcopy(cell)
    with localcontext() as ctx:
        ctx.prec = 100
        value = str((amount(cell) or D(0)) + delta)
    if result["status"] == "available":
        result["value"] = value
    else:
        result.update(known_value=value, value=None, status="partial",
                      reason=result.get("reason") or "Missing cash-flow inputs")
    result["source_paths"] = sorted({*result.get("source_paths", []), ref})
    return result


def recompute(lines, month, keys):
    """Re-sum each key from the statement's own component tree."""
    for key in keys:
        line = lines[key]
        cell = line["values"][month]
        parts = cell.get("components") or [
            {"id": child, "sign": 1} for child in CHILDREN.get(key, [])
        ]
        if not parts:
            raise ValueError(f"No component tree for {key}")
        if [p["id"] for p in parts] == [str(i) for i in range(len(parts))]:
            raise ValueError(f"{key} has index components; use the statement layout instead")
        line["values"][month] = total(
            [(p["id"], p["sign"], lines[p["id"]]["values"][month]) for p in parts]
        )


def finish(lines, periods, changed):
    for key in changed:
        row = lines[key]
        for month, period in periods.items():
            if period["state"] != "future":
                row["values"][month]["source_ref"] = period["revision"]
        elapsed = [p for p in periods.values() if p["state"] != "future"]
        selected = (
            elapsed[:1] if row.get("aggregation") == "first"
            else elapsed[-1:] if row.get("aggregation") == "last"
            else elapsed
        )
        row["total"] = total([(p["key"], 1, row["values"][p["key"]]) for p in selected])


def apply_moves(lines, month, moved, ref):
    deltas = defaultdict(D)
    for m in moved:
        deltas[m["to_line"]] += D(m["amount_usd"])
        source = "unclassified-net" if m["from_line"] == "unclassified" else m["from_line"]
        deltas[source] -= D(m["amount_usd"])
    for key, delta in deltas.items():
        cell = lines[key]["values"][month]
        if cell["status"] == "unavailable":
            # No reviewed source existed for this line; the records now supply it.
            lines[key]["values"][month] = metric(
                delta, quality="estimate", refs=[ref],
                reason="Reviewed event records; see the evidence file")
        else:
            lines[key]["values"][month] = shift(cell, delta, ref)
    return set(deltas)


GROVE_TREE = {
    "net-operating": ["sky-demand-receipts", "external-receipts",
                      "partner-revenue-share-receipts", "expenses-paid"],
    "net-investing": ["allocation-changes", "investments"],
    "net-financing": ["usds-drawn", "sky-contributions", "sky-expense-advances"],
    "net-cash-change": ["net-operating", "net-investing", "net-financing"],
}


def amend_grove(report, evidence, ref):
    lines = {r["id"]: r for r in report["lines"]}
    periods = {p["key"]: p for p in report["periods"]}
    changed = set()
    for month, item in evidence.items():
        if periods[month]["state"] != "complete" or periods[month]["stale"]:
            raise ValueError("Require closed, current Grove periods")
        stored = {k: D(v) for k, v in item["stored_line_sums"].items()}
        controls = {"unclassified-net": stored.get("unclassified", D(0))}
        controls.update({m["to_line"]: stored.get(m["to_line"], D(0)) for m in item["moved"]})
        controls.update({
            m["from_line"]: stored.get(m["from_line"], D(0))
            for m in item["moved"] if m["from_line"] != "unclassified"
        })
        for key, expected in controls.items():
            if abs((amount(lines[key]["values"][month]) or D(0)) - expected) > TOLERANCE:
                raise ValueError(f"Approved Grove {month} {key} differs from its stored evidence")
        changed |= apply_moves(lines, month, item["moved"], ref)
        for parent, children in GROVE_TREE.items():
            lines[parent]["values"][month] = total(
                [(c, 1, lines[c]["values"][month]) for c in children]
            )
        lines["reconciliation-gap"]["values"][month] = total([
            ("measured-change", 1, lines["measured-change"]["values"][month]),
            ("net-cash-change", -1, lines["net-cash-change"]["values"][month]),
        ])
        changed |= {*GROVE_TREE, "reconciliation-gap"}
    finish(lines, periods, changed)


def spark_accruals(lines, month, cutoff, income):
    from settle.revenue.cash_flow.accounting_bridge import allocation_yield_kept, sky_obligation
    from settle.revenue.cash_flow.build import income_metrics
    from settle.revenue.cash_flow.config import load

    fresh = {}
    accruals = income_metrics(fresh, income, cutoff, config=load(review=True), reviewed=True)
    # The D-272 bridge's issuer-claim reversal is retained from the approved month.
    fresh["allocation-yield-kept"] = allocation_yield_kept(
        accruals["source"], {r["id"] for r in income["lines"]},
        lines["issuer-rewards-noncash"]["values"][month],
    )
    fresh["sky-settlement-noncash"] = sky_obligation(cutoff)
    for key in ACCRUALS:
        lines[key]["values"][month] = fresh[key]


def running(lines, periods, key, parts):
    keys = [k for k, p in periods.items() if p["state"] != "future"]
    first = keys.index("2026-10")
    value = deepcopy(lines[key]["values"][keys[first - 1]])
    for month in keys[first:]:
        terms = [(part, sign, lines[part]["values"][month]) for part, sign in parts]
        bridge = lines["earned-not-received"]["values"][month]
        if key == "msc-receivable" and any(
            n in bridge for n in ("sky_staking_income_component", "steakhouse_income_component")
        ):
            terms[0] = ("approved-msc-entitlement", 1, bridge.get("approved_msc_component") or metric(
                reason="Approved MSC entitlement is missing from the income-to-cash bridge"))
        value = total([("opening", 1, value), *terms])
        lines[key]["values"][month] = deepcopy(value)


def amend_spark(report, income, evidence, ref):
    from settle.revenue.spark_bridge_stocks import reviewed_cctp_v2_claims

    lines = {r["id"]: r for r in report["lines"]}
    periods = {p["key"]: p for p in report["periods"]}
    changed = set(ACCRUALS)
    for month, cutoff in MONTHS.items():
        if periods[month]["state"] != "complete" or periods[month]["stale"]:
            raise ValueError("Require closed, current Spark periods")
        spark_accruals(lines, month, cutoff, income)
    # Lines that receive November moves must be empty in the approved month.
    for m in evidence["2026-11"]["moved"]:
        cell = lines[m["to_line"]]["values"]["2026-11"]
        if amount(cell) not in (None, D(0)):
            raise ValueError(f"Approved November {m['to_line']} already holds classified cash")
    changed |= apply_moves(lines, "2026-11", evidence["2026-11"]["moved"], ref)
    # Reviewed CCTP v2 messages burned by Nov 30 and minted Dec 1 stay Spark cash.
    claims = reviewed_cctp_v2_claims("2026-11-30")
    transit = sum((D(c["amount_usdc"]) for c in claims), D(0))
    bridge_ref = "cctp_v2_reviewed:" + digest(claims)
    for key in ("closing-cash", "measured-cash", "cash-in-transit", "measured-change"):
        lines[key]["values"]["2026-11"] = shift(lines[key]["values"]["2026-11"], transit, bridge_ref)
    december = periods["2026-12"]
    if december["state"] != "future":
        lines["opening-cash"]["values"]["2026-12"] = shift(
            lines["opening-cash"]["values"]["2026-12"], transit, bridge_ref)
        lines["measured-change"]["values"]["2026-12"] = shift(
            lines["measured-change"]["values"]["2026-12"], -transit, bridge_ref)
    changed |= {"closing-cash", "measured-cash", "cash-in-transit", "measured-change", "opening-cash"}
    tree = list(CHILDREN)
    gap_months = [k for k in ("2026-10", "2026-11", "2026-12") if periods[k]["state"] != "future"]
    for month in gap_months:
        if month in MONTHS:
            for parent in tree:
                lines[parent]["values"][month] = total(
                    [(c, 1, lines[c]["values"][month]) for c in CHILDREN[parent]
                     if c in lines]
                )
        lines["reconciliation-gap"]["values"][month] = total([
            ("measured-change", 1, lines["measured-change"]["values"][month]),
            ("net-cash-change", -1, lines["net-cash-change"]["values"][month]),
        ])
    changed |= {*tree, "reconciliation-gap"}
    running(lines, periods, "cumulative-gap", [("reconciliation-gap", 1)])
    running(lines, periods, "msc-receivable", [
        ("earned-not-received", -1), ("sky-allocation-receipts", -1), ("sky-demand-receipts", -1)])
    changed |= {"cumulative-gap", "msc-receivable"}
    finish(lines, periods, changed)


def bs_shift(cell, delta):
    """Move a balance-sheet amount, keeping its manifest-backed source refs.

    The dashboard accepts only refs listed in the statement's source_manifest,
    so the evidence file is cited on the cash-flow cells, not here.
    """
    result = deepcopy(cell)
    with localcontext() as ctx:
        ctx.prec = 100
        value = str(amount(cell) + delta)
    result["value" if result["status"] == "available" else "known_value"] = value
    return result


def cells(statement, key):
    return {m: amount(c) for m, c in
            next(r for r in statement["lines"] if r["id"] == key)["values"].items()}


def amend_spark_balance(report, before, after):
    """Carry the cash-flow amendments into the balance sheet lines derived from them.

    current_earnings and funds_from_offchain accumulate the cash-flow months;
    cash is the same measured closing perimeter as the cash-flow statement.
    """
    with localcontext() as ctx:
        ctx.prec = 100
        carry(report, before, after)


def carry(report, before, after):
    lines = {r["id"]: r for r in report["lines"]}
    periods = [p for p in report["periods"] if p["state"] != "future"]
    months = [p["key"] for p in periods if p["key"] >= "2026-10"]
    flows = {}
    for key in ("net-income", "funds-from-offchain", "closing-cash"):
        old, new = cells(before, key), cells(after, key)
        flows[key] = {m: (new[m] or D(0)) - (old[m] or D(0)) for m in months}
    cumulative = {"current_earnings": D(0), "funds_from_offchain": D(0)}
    for month in months:
        cumulative["current_earnings"] += flows["net-income"][month]
        cumulative["funds_from_offchain"] += flows["funds-from-offchain"][month]
        moves = {**cumulative, "cash": flows["closing-cash"][month]}
        moves["total_assets"] = moves["cash"]
        moves["total_equity"] = moves["current_earnings"] + moves["funds_from_offchain"]
        moves["liabilities_equity"] = moves["total_equity"]
        for key, delta in moves.items():
            if delta:
                lines[key]["values"][month] = bs_shift(lines[key]["values"][month], delta)
        for key in ("total_assets", "total_equity", "liabilities_equity"):
            parts = lines[key]["components"]
            known = sum((amount(lines[c["id"]]["values"][month]) or D(0)) * c["sign"] for c in parts)
            if abs(known - amount(lines[key]["values"][month])) > D("0.000001"):
                raise ValueError(f"Balance sheet {key} no longer sums for {month}")
    latest = periods[-1]["key"]
    for line in report["lines"]:
        line["total"] = deepcopy(line["values"][latest])


# --- balance sheets --------------------------------------------------------


def grove_balance_projection(meta, approved_report):
    """The approved Grove selection with the rebuilt October–November documents."""
    import asyncio
    import base64

    import httpx

    from settle.api.app import create_app
    from settle.revenue.entity.project import encode

    token = approved_report["selection"]
    selection = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    for month, revision in GROVE_BALANCE_MONTHS.items():
        selection["revisions"][int(month[5:]) - 1] = revision

    async def fetch():
        app = create_app(candidate_reader=True)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://r", timeout=600) as c:
                response = await c.get(
                    "/v3/reporting/balance-sheet",
                    params=dict(prime="grove", year=2026, revision=encode(selection)),
                )
                response.raise_for_status()
                return response.json()

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    report = asyncio.run(fetch())
    if report["as_of"] != meta["as_of"]:
        raise ValueError("Grove balance-sheet projection date differs from the approved release")
    return report


GROVE_EQUITY_TREE = {
    "equity.total": [
        ("equity.capital", 1),
        ("equity.token_awards", 1),
        ("equity.opening", 1),
        ("equity.offchain", 1),
        ("equity.retained", 1),
        ("equity.buybacks", 1),
    ],
    "liabilities_equity.total": [("liabilities.total", 1), ("equity.total", 1)],
    "balance-gap": [("assets.total", 1), ("liabilities_equity.total", -1)],
}


def tie_grove_retained(report, income):
    """Retained earnings = approved September closing + approved net income.

    The rebuilt documents carry the builder's own provisional opening and
    native current-year income; the published income statement for October–
    November is the reviewed amendment, so the balance sheet follows it.
    """
    lines = {r["id"]: r for r in report["lines"]}
    periods = {p["key"]: p for p in report["periods"]}
    net_income = {r["id"]: r for r in income["lines"]}["statement.net_income"]["values"]
    retained = lines["equity.retained"]["values"]
    value = amount(retained["2026-09"])
    if retained["2026-09"]["status"] != "available":
        raise ValueError("Approved September retained earnings unavailable")
    for month in MONTHS:
        original = {"equity.retained": deepcopy(retained[month])}
        cell = net_income[month]
        if cell["status"] != "available":
            raise ValueError(f"Approved Grove {month} net income unavailable")
        with localcontext() as ctx:
            ctx.prec = 100
            value = value + amount(cell)
        retained[month] = {
            **metric(value, recognition="closing_balance", refs=[
                "approved-income:" + income["report_hash"],
                "approved-balance-sheet:2026-09",
            ]),
            "basis": "approved_september_retained_plus_approved_net_income",
            "source_ref": periods[month]["revision"],
        }
        for key, parts in GROVE_EQUITY_TREE.items():
            terms = [(c, sign, lines[c]["values"][month]) for c, sign in parts]
            if key == "equity.total":
                # Control: the explicit tree must reproduce the projected total
                # before retained earnings are replaced.
                projected = lines[key]["values"][month]
                before = total([(c, s, original[c]) if c == "equity.retained" else (c, s, cell)
                                for c, s, cell in terms])
                if amount(before) != amount(projected):
                    raise ValueError(f"Grove {month} equity tree does not reproduce the projection")
            lines[key]["values"][month] = {
                **total(terms),
                "recognition": "closing_balance",
                "source_ref": periods[month]["revision"],
            }
    latest = [p["key"] for p in report["periods"] if p["state"] != "future"][-1]
    for line in report["lines"]:
        line["total"] = deepcopy(line["values"][latest])


def spark_pending_msc(month):
    """MSC #15: approved November figures awaiting the spell (D-018).

    Reads the same pending record the Spark cash flow uses. A reporting accrual
    only; October stays on the executed gross ledger.
    """
    from settle.revenue import msc_gross_ledger

    cutoff = date.fromisoformat(month + "-01")
    cutoff = date(cutoff.year + cutoff.month // 12, cutoff.month % 12 + 1, 1) - timedelta(days=1)
    cells = {}
    for target, leg in (("msc_receivable", "receivable"), ("msc_payable", "payable")):
        found = msc_gross_ledger.earned_components(leg, cutoff)
        if found is None or found[1] != msc_gross_ledger.PENDING_BASIS:
            raise ValueError(f"No approved pending MSC {leg} for {month}")
        rows, basis, _ = found
        cells[target] = {
            "status": "available",
            "quality": "supported",
            "value": str(sum((D(r["amount"]) for r in rows), D(0))),
            "known_value": None,
            "reason": None,
            "recognition": "closing_balance",
            "basis": basis,
            "source_paths": sorted({r["source"] for r in rows}
                                   | {"src/settle/revenue/spark_msc_pending.v1.json"}),
        }
    return cells


DEPOSITS_REVIEWED_THROUGH = "2026-11"
DEPOSIT_ROW = "other.investment_deposits"


def spark_investment_deposits(report):
    """D-278: deposits paid towards an investment sit in Other assets at the amount paid.

    Spark's 3,000,000 USDC sent to Galaxy on 30 Nov 2026 is interim collateral
    for the SKY forward purchase, returned or applied when the trade settles.
    It is reviewed through November only: later months stay unavailable until
    the return or the purchase is recorded.
    """
    from settle.revenue.cash_flow.reviewed import investment_deposits

    records = investment_deposits()
    lines = report["lines"]
    if any(r["id"] == DEPOSIT_ROW for r in lines):
        raise ValueError("Spark investment deposits are already on the balance sheet")
    anchor = next(i for i, r in enumerate(lines) if r["id"] == "investment.arkis_safe")
    template = lines[anchor]
    values = {}
    for period in report["periods"]:
        month = period["key"]
        cell = {k: template["values"][month][k] for k in ("unit",)}
        refs = [period["sources"]["stocks"]] if period["sources"].get("stocks") else []
        if period["state"] == "future" or month > DEPOSITS_REVIEWED_THROUGH:
            cell.update(value=None, known_value=None, status="unavailable",
                        recognition="closing_balance", quality="supported",
                        basis="reviewed_investment_deposit_d278",
                        reason="Deposit not reviewed after November 2026",
                        source_paths=[], source_refs=[])
        else:
            paid = [r for r in records
                    if datetime.fromtimestamp(r["timestamp"], UTC).strftime("%Y-%m") <= month]
            cell.update(
                value=str(-sum((D(r["amount_usd"]) for r in paid), D(0))),
                known_value=None, status="available", recognition="closing_balance",
                quality="supported", basis="reviewed_investment_deposit_d278", reason=None,
                source_paths=[f"{r['chain']}:{r['tx_hash']}:{r['log_index']}" for r in paid]
                + (["src/settle/revenue/cash_flow/investment-deposits.spark-2026.v1.json"]
                   if paid else []),
                source_refs=refs,
            )
        values[month] = cell
    row = {
        "id": DEPOSIT_ROW, "label": "Investment deposits paid", "parent": "assets",
        "depth": template["depth"], "kind": template["kind"], "components": [],
        "values": values, "total": None, "aggregation": "last",
    }
    lines.insert(anchor + 1, row)
    totals = next(r for r in lines if r["id"] == "total_assets")["components"]
    at = next(i for i, c in enumerate(totals) if c["id"] == "investment.arkis_safe")
    totals.insert(at + 1, {"id": DEPOSIT_ROW, "sign": 1})


def fill_spark_balance(report, cash):
    """November accrued expenses, tokens awarded and MSC #15 from the amended cash flow."""
    from settle.revenue import spark_opening_equity, spark_payables

    spark_investment_deposits(report)
    lines = {r["id"]: r for r in report["lines"]}
    periods = report["periods"]
    cash_lines = {r["id"]: r for r in cash["lines"]}
    by_key = {p["key"]: p for p in periods}
    for month in MONTHS:
        payables = spark_payables.project(month, periods, cash_lines, spark_payables.V1)
        payables["source_paths"].extend(payables.get("source_refs", []))
        payables["source_refs"] = [by_key[month]["sources"]["stocks"]]
        awards = spark_opening_equity.project(
            month, periods, cash_lines, spark_opening_equity.V4
        )["token_awards"]
        awards.update(recognition="closing_balance", source_refs=sorted(
            {by_key[month]["sources"]["stocks"]}
            | {p["sources"]["cash"] for p in periods
               if p["key"] <= month and p["sources"].get("cash")}
        ))
        for key, cell in (("payables", payables), ("token_awards", awards)):
            approved_cell = lines[key]["values"][month]
            if month == "2026-10":
                # Control: October was already complete; it must reproduce.
                if amount(cell) != amount(approved_cell) or cell["status"] != approved_cell["status"]:
                    raise ValueError(f"Spark October {key} does not reproduce")
                continue
            lines[key]["values"][month] = cell
        if month == "2026-11":
            for key, cell in spark_pending_msc(month).items():
                if lines[key]["values"][month]["status"] == "available":
                    raise ValueError(f"Spark November {key} is already sourced")
                old = lines[key]["values"][month]
                lines[key]["values"][month] = {**old, **cell}
        for key in ("total_assets", "total_liabilities", "total_equity", "liabilities_equity"):
            old = lines[key]["values"][month]
            parts = lines[key].get("components") or old.get("components")
            refreshed = total([(c["id"], c["sign"], lines[c["id"]]["values"][month]) for c in parts])
            lines[key]["values"][month] = {
                **old,
                **{k: refreshed[k] for k in ("value", "known_value", "status", "quality", "reason")},
                "source_refs": sorted({
                    r for c in parts for r in lines[c["id"]]["values"][month].get("source_refs", [])
                }),
            }
    latest = [p["key"] for p in periods if p["state"] != "future"][-1]
    for line in report["lines"]:
        line["total"] = deepcopy(line["values"][latest])


def stage():
    root = approved.ROOT
    if approved.release_pointer(root)[0]["release"] != RELEASE:
        raise ValueError("Rebase and review against the new approved release first")
    evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    ref = "reconciliation/2026-11/native-oct-nov-reclassification.json#" + digest(evidence)
    entries = {(m["prime"], m["view"]): (m, b) for m, b in retained_statements(root, approved.SCOPES)}
    income_meta, income_body = entries["spark", "income"]
    if income_meta["revision"] != APPROVED_INCOME:
        raise ValueError("Spark income differs from the reviewed statement")
    income = approved.validate_statement(income_body, income_meta)
    def publish(prime, view, report, meta):
        report.pop("report_hash", None)
        report["report_hash"] = digest(report)
        revision, compressed = candidates.project(
            report, prime, 2026, view, date.fromisoformat(meta["as_of"])
        )
        entries[prime, view] = ({**meta, "revision": revision}, gzip.decompress(compressed))

    for prime in ("grove", "spark"):
        meta, body = entries[prime, "cash-flow"]
        report = approved.validate_statement(body, meta)
        before = deepcopy(report)
        if prime == "grove":
            amend_grove(report, evidence["grove"], ref)
        else:
            amend_spark(report, income, evidence["spark"], ref)
            bs_meta, bs_body = entries["spark", "balance-sheet"]
            balance = approved.validate_statement(bs_body, bs_meta)
            amend_spark_balance(balance, before, report)
            with localcontext() as ctx:
                ctx.prec = 100
                fill_spark_balance(balance, report)
            publish("spark", "balance-sheet", balance, bs_meta)
        publish(prime, "cash-flow", report, meta)
    grove_meta, grove_body = entries["grove", "balance-sheet"]
    grove_income = approved.validate_statement(*entries["grove", "income"][::-1])
    grove_balance = grove_balance_projection(
        grove_meta, approved.validate_statement(grove_body, grove_meta)
    )
    with localcontext() as ctx:
        ctx.prec = 100
        tie_grove_retained(grove_balance, grove_income)
    publish("grove", "balance-sheet", grove_balance, grove_meta)
    write_release(
        root,
        list(entries.values()),
        "Native October–November cash flows and balance sheets for Spark and Grove",
        "HEAD",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("evidence", "stage"))
    {"evidence": collect, "stage": stage}[parser.parse_args().step]()
