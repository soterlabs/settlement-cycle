"""One-time native reclassification of Spark and Grove October–November 2026 cash flows.

Replaces workbook-pinned cells with values derived by the repository's own
classifiers and registries:

* Grove: grove-payments.json records and the post-rotation Agora routes,
  re-run by ``entity.build.cash_rows`` over the stored month evidence.
* Spark: the executed MSC #14 split (settlements.json), D-257 off-chain funds,
  D-278 investment deposits, reviewed CCTP v2 claims in transit at the cutoff,
  and accruals from the approved income statement through ``income_metrics``,
  the D-272 bridge and the MSC earning ledgers.

``evidence`` (needs the reporting database) writes the moved-event evidence.
``stage`` (offline) checks that evidence against the approved cells and
publishes the amended statements as a new approved release.

Run via ``python -m scripts.stage_oct_nov_native_reconciliation evidence|stage``.
"""

import argparse
import gzip
import json
import os
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, date, datetime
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
        _, events, _ = cash_rows(evidence, doc["income"], config, payments, doc["native_positions"])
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
        if any(m["from_line"] != "unclassified" for m in moved):
            raise ValueError("Only unclassified Grove events may move")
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
        deltas["unclassified-net"] -= D(m["amount_usd"])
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
            publish("spark", "balance-sheet", balance, bs_meta)
        publish(prime, "cash-flow", report, meta)
    write_release(
        root,
        list(entries.values()),
        "Native October–November cash classification for Spark and Grove",
        "HEAD",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("evidence", "stage"))
    {"evidence": collect, "stage": stage}[parser.parse_args().step]()
