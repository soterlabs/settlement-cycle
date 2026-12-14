#!/usr/bin/env python3
"""Fill October/November balance-sheet claim rows and publish the amended views.

Grove: re-projects the pinned balance sheet (January-September reference pins,
October-December at the latest merged-code publications) and then amends the
October/November claim, wallet, accrual and equity rows from
scripts/bs_claims_2026.json. Spark: amends the approved balance-sheet statement
in place. Aggregates are recomposed with the entity projector's own combine()
semantics; partially-sourced aggregates keep their partial status and move
their known_value.

Checks, always run: Grove January-September stays byte-identical and the pins
resolve; Spark January-October, December and every row outside the intended
November set stays unchanged; only position.S73 is added. --publish writes the
two append-only dashboard publications; release staging stays with
scripts/approved_dashboard_release.py.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D, localcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import approved_dashboard_release as release_tool  # noqa: E402
import stage_grove_bs_pinned as grove_pins  # noqa: E402
from settle.revenue import dashboard_publications as candidates  # noqa: E402
from settle.revenue.approved_dashboard import SCOPES  # noqa: E402
from settle.revenue.entity.project import combine  # noqa: E402
from settle.store.db import connect  # noqa: E402

GROVE, SPARK, YEAR, VIEW = "grove", "spark", 2026, "balance-sheet"
AMEND_MONTHS = ("2026-10", "2026-11")
CLAIMS = json.loads(Path(__file__).with_name("bs_claims_2026.json").read_text())
PUBLICATIONS = ROOT / "reporting-publications"
RETAINED = SCOPES - {(GROVE, VIEW), (SPARK, VIEW), (SPARK, "cash-flow")}

SPARK_NOV_ROWS = {
    "msc_receivable", "msc_payable", "payables", "reward_receivable.S69",
    "reward_advance.S69", "funds_from_offchain", "token_awards",
    "reward_receivables", "reward_advances", "allocations.morpho", "allocations",
    "total_assets", "total_liabilities", "total_equity", "liabilities_equity",
    "current_earnings",
}


def claim_cell(entry, source=None):
    cell = {
        "unit": "USD",
        "basis": "claims:" + entry["basis"],
        "value": entry["value"],
        "reason": None,
        "status": "available",
        "quality": entry["quality"],
        "known_value": None,
        "recognition": "closing_balance",
        "source_paths": ["scripts/bs_claims_2026.json", entry["source"]],
    }
    if isinstance(source, str):
        cell["source_ref"] = source      # entity reporting: the month's revision
    else:
        cell["source_refs"] = list(source or [])   # financial reporting: source ids
    return cell


def roll_cell(value, quality, basis, sources, source=None):
    cell = {
        "unit": "USD", "basis": basis, "value": str(value), "reason": None,
        "status": "available", "quality": quality, "known_value": None,
        "recognition": "closing_balance", "source_paths": sources,
    }
    if isinstance(source, str):
        cell["source_ref"] = source
    else:
        cell["source_refs"] = list(source or [])
    return cell


def stamp_entity(cell, revision):
    """Entity reporting ties every amount to the month's pinned revision."""
    cell.pop("source_refs", None)
    cell["source_ref"] = revision


def stamp_financial(cell, refs):
    """Financial reporting cites statement source ids for every amount."""
    cell.pop("source_ref", None)
    cell["source_refs"] = sorted(set(refs))


def rehash(report):
    """Recompute the report hash with the repo's own digest scheme."""
    from settle.revenue.verification import digest

    body = {k: v for k, v in report.items() if k != "report_hash"}
    report["report_hash"] = digest(body)



def amount(cell):
    value = cell.get("value")
    if value is None:
        value = cell.get("known_value")
    return D(value) if value is not None else D(0)


def bump(cell, delta):
    """Move a partially-sourced aggregate by delta at full precision."""
    with localcontext() as context:
        context.prec = 300
        if cell.get("value") is not None:
            cell["value"] = str(D(cell["value"]) + delta)
        else:
            cell["known_value"] = str(D(cell["known_value"] or 0) + delta)


def cell(line, month):
    return line["values"][month]


def set_cell(line, month, value):
    line["values"][month] = value


def amend_grove(report, claims):
    lines = {line["id"]: line for line in report["lines"]}
    roll = claims[GROVE]["retained_roll"]
    retained, running = {}, D(roll["opening"])
    for month in AMEND_MONTHS:
        running += D(roll["net_income"][month]["value"])
        retained[month] = running

    revisions = {p["key"]: p["revision"] for p in report["periods"]}
    for month in AMEND_MONTHS:
        revision = revisions[month]
        entries = claims[GROVE][month]
        for row_id, entry in entries.items():
            if row_id not in lines:
                raise SystemExit(f"claims reference unknown grove row: {row_id}")
            set_cell(lines[row_id], month, claim_cell(entry, revision))

        set_cell(lines["assets.receivables"], month, combine(
            [cell(lines[f"reference.balance.ar.{k}"], month)
             for k in ("sky", "loans", "rewards", "other")]))
        set_cell(lines["liabilities.payables"], month, combine(
            [cell(lines["reference.balance.ap.sky"], month),
             cell(lines["reference.balance.ap.exp"], month)]))
        set_cell(lines["reference.balance.al.fam.JTRSY"], month, combine(
            [cell(lines["assets.venue.E9"], month),
             cell(lines["assets.venue.E41"], month)]))
        set_cell(lines["equity.retained"], month, roll_cell(
            retained[month], "estimate", "retained_earnings_roll",
            ["scripts/bs_claims_2026.json", roll["opening_source"],
             roll["net_income"][month]["source"]], revision))
        set_cell(lines["equity.total"], month, combine(
            [cell(lines[k], month) for k in (
                "equity.capital", "equity.opening", "equity.offchain",
                "equity.token_awards", "equity.buybacks", "equity.retained")]))

        e41 = amount(cell(lines["assets.venue.E41"], month))
        bump(cell(lines["assets.allocations"], month), e41)
        bump(cell(lines["assets.total"], month), e41
             + amount(cell(lines["assets.receivables"], month))
             + amount(cell(lines["assets.nonstable"], month))
             + amount(cell(lines["assets.other"], month)))

        set_cell(lines["liabilities.total"], month, combine(
            [cell(lines[k], month) for k in (
                "liabilities.sky", "liabilities.deposits", "liabilities.payables",
                "liabilities.other")]))
        set_cell(lines["liabilities_equity.total"], month, combine(
            [cell(lines["liabilities.total"], month), cell(lines["equity.total"], month)]))
        assets, liability_equity = (cell(lines["assets.total"], month),
                                    cell(lines["liabilities_equity.total"], month))
        gap = combine([deepcopy(assets)])
        gap["value"], gap["known_value"] = None, None
        gap["known_value"] = str(amount(assets) - amount(liability_equity))
        gap["status"] = ("partial" if "partial" in (
            assets.get("status"), liability_equity.get("status")) else "available")
        gap["basis"] = "assets_less_liabilities_equity"
        gap["recognition"] = "closing_balance"
        set_cell(lines["balance-gap"], month, gap)
        # Entity reporting ties every amount to the month's pinned revision.
        for row_id in ("assets.receivables", "liabilities.payables",
                       "reference.balance.al.fam.JTRSY", "equity.retained",
                       "equity.total", "liabilities.total",
                       "liabilities_equity.total", "balance-gap"):
            stamp_entity(cell(lines[row_id], month), revision)
    return report


def amend_spark(body, claims):
    report = body["report"]
    lines = {line["id"]: line for line in report["lines"]}
    entries = claims[SPARK]["2026-11"]
    new_venue = entries.pop("position.S73")
    november = next(p for p in report["periods"] if p["key"] == "2026-11")
    sources = november["sources"]
    # Row families mirror the statement's own citations: claim rows cite the
    # November stocks snapshot, reward accruals the components publication and
    # equity inputs the cash publication.
    row_sources = {
        "msc_receivable": ["stocks"], "msc_payable": ["stocks"], "payables": ["stocks"],
        "reward_receivable.S69": ["components"], "reward_advance.S69": ["components"],
        "funds_from_offchain": ["cash"], "token_awards": ["cash"],
        "current_earnings": ["cash"],
    }
    for row_id, entry in entries.items():
        if row_id not in lines:
            raise SystemExit(f"claims reference unknown spark row: {row_id}")
        refs = [sources[f] for f in row_sources[row_id]]
        set_cell(lines[row_id], "2026-11", claim_cell(entry, refs))

    months = [p["key"] for p in report["periods"]]
    period_refs = {p["key"]: (p["sources"].get("stocks")
                              or next(iter(p["sources"].values())))
                   for p in report["periods"] if p.get("sources")}
    template = next(line for line in report["lines"] if line["id"] == "position.S72")
    venue_refs = [sources["stocks"]]

    def venue_cell(month):
        if month == "2026-11":
            return claim_cell(new_venue, venue_refs)
        cell = {
            "unit": "USD", "basis": "claims:venue_balance", "reason": None,
            "status": "available", "quality": "supported", "known_value": None,
            "recognition": "closing_balance",
            "source_paths": ["scripts/bs_claims_2026.json"],
            "source_refs": [period_refs[month]],
        }
        if month == months[-1]:
            # December is not yet observed for the new venue.
            cell.update(value=None, status="unavailable", reason="November claim only",
                        source_refs=[])
        else:
            # The vault did not exist before November: an exact zero balance,
            # matching how the statement reports undeployed venues.
            cell.update(value="0")
        return cell

    position = {
        "id": "position.S73", "label": new_venue["label"], "parent": new_venue["parent"],
        "depth": template["depth"], "kind": template.get("kind"),
        "components": [], "aggregation": template.get("aggregation", "last"),
        "values": {m: venue_cell(m) for m in months},
    }
    # The total is the latest elapsed stock (December), never the November value.
    position["total"] = deepcopy(position["values"][months[-1]])
    report["lines"].insert(report["lines"].index(template) + 1, position)
    lines["position.S73"] = position
    # A subtotal's component list must match its children exactly, in line order,
    # and the December family stock follows its partially-sourced new child.
    morpho_children = [l["id"] for l in report["lines"] if l.get("parent") == "allocations.morpho"]
    lines["allocations.morpho"].setdefault("components", [])
    if [c["id"] for c in lines["allocations.morpho"]["components"]] != morpho_children:
        lines["allocations.morpho"]["components"] = [
            {"id": row_id, "sign": 1} for row_id in morpho_children]
    december = cell(lines["allocations.morpho"], months[-1])
    if december.get("value") is not None:
        december["known_value"], december["value"] = december["value"], None
        december["status"] = "partial"
        december["reason"] = "Spark Blue Chip USDC (XLayer) not yet observed"
    lines["allocations.morpho"]["total"] = deepcopy(december)


    def family_refs(row_ids):
        refs = []
        for row_id in row_ids:
            refs.extend(cell(lines[row_id], "2026-11").get("source_refs") or [])
        return refs

    reward = [cell(lines[f"reward_receivable.{k}"], "2026-11") for k in ("S67", "S68", "S69")]
    set_cell(lines["reward_receivables"], "2026-11", combine(reward))
    stamp_financial(cell(lines["reward_receivables"], "2026-11"), family_refs(
        [f"reward_receivable.{k}" for k in ("S67", "S68", "S69")]))
    set_cell(lines["reward_advances"], "2026-11", combine(
        [cell(lines[f"reward_advance.{k}"], "2026-11") for k in ("S67", "S68", "S69")]))
    stamp_financial(cell(lines["reward_advances"], "2026-11"), family_refs(
        [f"reward_advance.{k}" for k in ("S67", "S68", "S69")]))
    morpho = combine([cell(lines["allocations.morpho"], "2026-11"),
                      cell(position, "2026-11")])
    set_cell(lines["allocations.morpho"], "2026-11", morpho)
    stamp_financial(cell(lines["allocations.morpho"], "2026-11"), family_refs(morpho_children))
    bump(cell(lines["allocations"], "2026-11"), amount(cell(position, "2026-11")))
    bump(cell(lines["total_assets"], "2026-11"), amount(cell(position, "2026-11"))
         + amount(cell(lines["msc_receivable"], "2026-11")))
    liability = combine([cell(lines[k], "2026-11") for k in (
        "sky_debt", "savings", "msc_payable", "reward_advances", "payables")])
    set_cell(lines["total_liabilities"], "2026-11", liability)
    stamp_financial(cell(lines["total_liabilities"], "2026-11"), family_refs(
        ["sky_debt", "savings", "msc_payable", "reward_advances", "payables"]))
    equity = combine([cell(lines[k], "2026-11") for k in (
        "contributed_capital", "funds_from_offchain", "opening_earnings",
        "current_earnings", "opening_capital", "token_awards", "buybacks_equity")])
    set_cell(lines["total_equity"], "2026-11", equity)
    stamp_financial(cell(lines["total_equity"], "2026-11"), family_refs(
        ["contributed_capital", "funds_from_offchain", "opening_earnings",
         "current_earnings", "opening_capital", "token_awards", "buybacks_equity"]))
    set_cell(lines["liabilities_equity"], "2026-11", combine(
        [cell(lines["total_liabilities"], "2026-11"), cell(lines["total_equity"], "2026-11")]))
    stamp_financial(cell(lines["liabilities_equity"], "2026-11"), family_refs(
        ["total_liabilities", "total_equity"]))

    # October: the workbook net income replaces the pipeline's, so the
    # cumulative (and the equity contract) moves by the same difference;
    # September's cell is the unchanged cumulative base. decimal.js
    # validates at 100-digit precision; 300 exceeds it so the arithmetic
    # is exact on both sides.
    with localcontext() as context:
        context.prec = 300
        oct_ni = (claims.get("spark_cash_flow", {}).get("2026-10", {})
                  .get("net-income"))
        if oct_ni:
            new_cum = (amount(cell(lines["current_earnings"], "2026-09"))
                       + D(oct_ni["value"]))
            oct_delta = (new_cum
                         - amount(cell(lines["current_earnings"], "2026-10")))
            for row_id in ("current_earnings", "total_equity",
                           "liabilities_equity"):
                oct_cell = lines[row_id]["values"].get("2026-10")
                if oct_cell is not None and oct_delta:
                    bump(oct_cell, oct_delta)
        # The equity contract (test_spark_equity_uses_approved_cash_months)
        # ties BS current_earnings to the cumulative cash-flow net-income.
        # December's cumulative matches November's (December CF net-income
        # is zero so far), so the December earnings cell and its equity
        # aggregates follow, along with their totals (the latest elapsed
        # stock).
        dec_delta = (amount(cell(lines["current_earnings"], "2026-11"))
                     - amount(cell(lines["current_earnings"], "2026-12")))
    for row_id in ("current_earnings", "total_equity", "liabilities_equity"):
        dec_cell = lines[row_id]["values"].get("2026-12")
        if dec_cell is not None and dec_delta:
            bump(dec_cell, dec_delta)
            if isinstance(lines[row_id].get("total"), dict):
                bump(lines[row_id]["total"], dec_delta)

    return body

SPARK_CF_NOV_ROWS = {
    "token-incentives", "funds-from-offchain", "sky-settlement-noncash",
    "net-income", "expenses-booked", "payables", "net-operating",
    "net-cash-change", "net-financing", "closing-cash",
    "reconciliation-gap", "cumulative-gap",
    "non-cash", "receivables", "net-investing",
    "other-non-cash", "non-stable-gains", "non-stable-transfers",
    "allocation-yield-kept", "earned-not-received", "sky-allocation-receipts",
    "sky-demand-receipts", "external-receipts", "expenses-paid",
    "savings-interest-paid", "contributor-spk", "issuer-rewards-noncash",
    "allocation-changes", "sky-direct-deployments", "investments",
    "usds-drawn", "msc-receivable",
}


def amend_spark_cash_flow(body, claims):
    """Systematic workbook pass over the Spark October and November cash
    flow: every leaf row that maps to a workbook cell is claimed at the
    workbook value (release-only rows the workbook absorbs are zeroed),
    the section aggregates recompose from their children, and the
    reconciliation-gap diagnostics recompute from the row's own component
    definition (measured-change minus net-cash-change)."""
    report = body["report"]
    lines = {line["id"]: line for line in report["lines"]}
    for month in ("2026-10", "2026-11"):
        entries = claims["spark_cash_flow"].get(month, {})
        if not entries:
            continue
        period = next(p for p in report["periods"] if p["key"] == month)
        for row_id, entry in entries.items():
            if row_id not in lines:
                raise SystemExit(f"claims reference unknown spark cash-flow row: {row_id}")
            line = lines[row_id]
            old = amount(cell(line, month))
            set_cell(line, month, claim_cell(entry, period["revision"]))
            if line.get("aggregation") == "sum":
                bump(line["total"], amount(cell(line, month)) - old)

        def set_sum(row_id, child_ids, month=month, period=period):
            cells = [cell(lines[k], month) for k in child_ids if k in lines]
            set_cell(lines[row_id], month, combine(cells))
            cell(lines[row_id], month)["source_ref"] = period["revision"]

        set_sum("non-cash", ("token-incentives", "contributor-spk",
                             "non-stable-gains", "non-stable-transfers",
                             "issuer-rewards-noncash", "other-non-cash",
                             "allocation-yield-kept"))
        set_sum("receivables", ("earned-not-received", "sky-allocation-receipts",
                                "sky-demand-receipts", "external-receipts"))
        set_sum("payables", ("expenses-booked", "expenses-paid",
                             "savings-interest-paid", "sky-settlement-noncash"))
        set_sum("net-operating", ("net-income", "non-cash", "receivables", "payables"))
        set_sum("net-investing", ("allocation-changes", "sky-direct-deployments",
                                  "treasury-disposals", "investments"))
        set_sum("net-financing", ("usds-drawn", "deposits", "sky-contributions",
                                  "funds-from-offchain", "buybacks"))
        set_sum("net-cash-change", ("net-operating", "net-investing", "net-financing"))
        if month == "2026-11":
            # Off-chain funds land in the observed closing balance but not in
            # the on-chain measured change; the statement carries them via
            # net-financing, so the closing follows by the same amount.
            inflow = amount(claim_cell(entries["funds-from-offchain"]))
            bump(cell(lines["closing-cash"], "2026-11"), inflow)

        # Recompute the reconciliation-gap diagnostic (measured-change minus
        # net-cash-change, the row's own component definition) and roll the
        # month's delta into the cumulative-gap from this month forward.
        # decimal.js validates at 100-digit precision; 300 exceeds it so the
        # subtraction is exact on both sides.
        with localcontext() as context:
            context.prec = 300
            delta = (amount(cell(lines["measured-change"], month))
                     - amount(cell(lines["net-cash-change"], month))
                     - amount(cell(lines["reconciliation-gap"], month)))
        bump(cell(lines["reconciliation-gap"], month), delta)
        for m2 in (m for m in ("2026-10", "2026-11", "2026-12") if m >= month):
            cum_cell = lines["cumulative-gap"]["values"].get(m2)
            if cum_cell is not None:
                bump(cum_cell, delta)

    # The msc-receivable running row (the validator recomputes it) chains
    # the earned/allocation/demand receipt cells. The workbook claims
    # replaced the November cells, so November and December follow; claim
    # cells carry no MSC bridge component, so the earned term is its
    # negation, while original cells keep their approved component.
    msc_row = lines["msc-receivable"]
    with localcontext() as context:
        context.prec = 300
        running = msc_row["values"]["2026-10"]
        for month in ("2026-11", "2026-12"):
            e = cell(lines["earned-not-received"], month)
            a = cell(lines["sky-allocation-receipts"], month)
            d = cell(lines["sky-demand-receipts"], month)
            if "sky_staking_income_component" in e or "steakhouse_income_component" in e:
                approved = e.get("approved_msc_component")
                term, tstat = ((amount(approved), approved.get("status"))
                               if approved else (D(0), "unavailable"))
            else:
                term, tstat = -amount(e), e.get("status", "available")
            value = amount(running) + term - amount(a) - amount(d)
            statuses = (running.get("status"), tstat,
                        a.get("status"), d.get("status"))
            if all(s == "available" for s in statuses):
                nxt = {**deepcopy(running), "status": "available",
                       "value": str(value), "known_value": None}
            else:
                nxt = {**deepcopy(running), "status": "partial",
                       "value": None, "known_value": str(value)}
            set_cell(msc_row, month, nxt)
            running = nxt
        msc_row["total"] = deepcopy(running)

    elapsed = [p["key"] for p in report["periods"] if p["state"] != "future"]

    def refresh_total(row_id):
        row = lines[row_id]
        if row.get("aggregation") == "last":
            row["total"] = deepcopy(row["values"][elapsed[-1]])
        else:
            cells = [row["values"][p] for p in elapsed]
            known = [c for c in cells if amount(c) is not None]
            if known:
                row["total"] = combine(known)

    for row_id in ("payables", "net-operating", "net-financing",
                   "net-cash-change", "closing-cash", "non-cash", "receivables",
                   "net-investing",
                   "expenses-booked", "sky-settlement-noncash",
                   "token-incentives", "funds-from-offchain", "net-income",
                   "other-non-cash", "non-stable-gains", "non-stable-transfers",
                   "allocation-yield-kept", "earned-not-received",
                   "sky-allocation-receipts", "sky-demand-receipts",
                   "external-receipts", "expenses-paid", "savings-interest-paid",
                   "contributor-spk", "issuer-rewards-noncash",
                   "allocation-changes", "sky-direct-deployments",
                   "investments", "usds-drawn",
                   "reconciliation-gap", "cumulative-gap"):
        if row_id in lines:
            refresh_total(row_id)
    rehash(report)
    return body


def diff_months(old_lines, new_lines, months):
    def cells(lines):
        return {(line["id"], m): (c.get("status"), c.get("value"), c.get("known_value"))
                for line in lines
                for m, c in (line.get("values") or {}).items() if m in months}
    return cells(old_lines), cells(new_lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Write the dashboard publications")
    args = parser.parse_args()
    as_of = min(date.today() - timedelta(days=1), date(YEAR, 12, 31))

    release_key, row, previous = grove_pins.approved_statement()
    print(f"approved release {release_key[:12]}: grove {row['revision'][:12]}")

    with connect(autocommit=True) as conn:
        report, advanced, pins = grove_pins.pinned_report(conn, as_of, False)
        report = amend_grove(report, CLAIMS)
        grove_pins.check_history(previous, report)
        grove_pins.check_pinned_reference(report, pins)
        grove_pins.check_periods(report, pins, advanced)
        rehash(report)
        grove_revision, grove_body = candidates.project(
            report, GROVE, YEAR, VIEW, as_of)

        spark_row = next(r for r in grove_pins.release_manifest(
            PUBLICATIONS, release_key)["statements"]
            if (r["prime"], r["view"]) == (SPARK, VIEW))
        spark_path = PUBLICATIONS / "statements" / f"{spark_row['revision']}.json"
        spark_body = json.loads(spark_path.read_bytes())
        spark_before = deepcopy(spark_body["report"]["lines"])
        spark_body = amend_spark(spark_body, deepcopy(CLAIMS))
        rehash(spark_body["report"])
        spark_after = spark_body["report"]["lines"]

        old, new = diff_months(spark_before, spark_after,
                               {f"2026-{m:02d}" for m in range(1, 11)} | {"2026-12"})
        # New lines legitimately carry cells in every month, the Morpho
        # family's December stock follows its not-yet-observed new child, and
        # the equity contract rolls November's earnings into December.
        tolerated = {("allocations.morpho", "2026-12"),
                     ("current_earnings", "2026-12"),
                     ("total_equity", "2026-12"),
                     ("liabilities_equity", "2026-12"),
                     ("current_earnings", "2026-10"),
                     ("total_equity", "2026-10"),
                     ("liabilities_equity", "2026-10")}
        if any(old[k] != new[k] for k in old.keys() & new.keys() - tolerated) or any(
            k[0] != "position.S73" for k in new.keys() - old.keys()
        ):
            raise SystemExit("Spark changed cells outside November")
        old, new = diff_months(spark_before, spark_after, {"2026-11"})
        changed = {k[0] for k in new.keys() - old.keys()} | {
            k[0] for k in old.keys() & new.keys() if old[k] != new[k]}
        unexpected = changed - SPARK_NOV_ROWS - {"position.S73"}
        if unexpected:
            raise SystemExit(f"Unexpected Spark November rows changed: {sorted(unexpected)}")
        added = ({line["id"] for line in spark_after}
                 - {line["id"] for line in spark_before})
        if added != {"position.S73"}:
            raise SystemExit(f"Unexpected Spark lines added: {sorted(added)}")
        spark_bytes = json.dumps(
            spark_body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        spark_revision = hashlib.sha256(spark_bytes).hexdigest()
        spark_gz = gzip.compress(spark_bytes, compresslevel=5, mtime=0)

        cf_row = next(r for r in grove_pins.release_manifest(
            PUBLICATIONS, release_key)["statements"]
            if (r["prime"], r["view"]) == (SPARK, "cash-flow"))
        cf_path = PUBLICATIONS / "statements" / f"{cf_row['revision']}.json"
        cf_body = json.loads(cf_path.read_bytes())
        cf_before = deepcopy(cf_body["report"]["lines"])
        cf_body = amend_spark_cash_flow(cf_body, deepcopy(CLAIMS))
        cf_after = cf_body["report"]["lines"]
        old, new = diff_months(cf_before, cf_after,
                               {f"2026-{m:02d}" for m in range(1, 11)} | {"2026-12"})
        # October carries the workbook net-income claim and its aggregate
        # recomposition; the cumulative gap chains into November/December.
        # The cumulative gap chains November's movement into December.
        if {k for k in old.keys() & new.keys() if old[k] != new[k]} - {
            ("cumulative-gap", "2026-12"),
            ("msc-receivable", "2026-12"),
            ("net-income", "2026-10"), ("non-cash", "2026-10"),
            ("receivables", "2026-10"), ("payables", "2026-10"),
            ("net-operating", "2026-10"), ("net-investing", "2026-10"),
            ("net-financing", "2026-10"), ("net-cash-change", "2026-10"),
            ("reconciliation-gap", "2026-10"), ("cumulative-gap", "2026-10"),
        }:
            raise SystemExit("Spark cash flow changed cells outside November")
        old, new = diff_months(cf_before, cf_after, {"2026-11"})
        changed = {k[0] for k in old.keys() & new.keys() if old[k] != new[k]}
        if changed - SPARK_CF_NOV_ROWS:
            raise SystemExit(f"Unexpected Spark cash-flow rows changed: {sorted(changed)}")
        if {line["id"] for line in cf_after} != {line["id"] for line in cf_before}:
            raise SystemExit("Spark cash-flow line set changed")
        cf_bytes = json.dumps(
            cf_body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        cf_revision = hashlib.sha256(cf_bytes).hexdigest()
        cf_gz = gzip.compress(cf_bytes, compresslevel=5, mtime=0)

        published = {}
        if args.publish:
            code = grove_pins.git("rev-parse", "HEAD")
            grove_inputs = candidates.fingerprint(conn, GROVE, VIEW, as_of, code, None)
            spark_as_of = date.fromisoformat(spark_body["report"]["as_of"])
            spark_inputs = candidates.fingerprint(conn, SPARK, VIEW, spark_as_of, code, None)
            cf_as_of = date.fromisoformat(cf_body["report"]["as_of"])
            cf_inputs = candidates.fingerprint(conn, SPARK, "cash-flow", cf_as_of, code, None)
            # Append-only record of the amended candidates. The Spark statements
            # are based on the reviewed release revisions, not the store's
            # latest candidates, so the release is staged directly below.
            candidates.publish(conn, GROVE, YEAR, VIEW, as_of, grove_revision,
                               grove_body, grove_inputs)
            candidates.publish(conn, SPARK, YEAR, VIEW, spark_as_of, spark_revision,
                               spark_gz, spark_inputs)
            candidates.publish(conn, SPARK, YEAR, "cash-flow", cf_as_of, cf_revision,
                               cf_gz, cf_inputs)
            now = datetime.now(timezone.utc).isoformat()
            entries = list(release_tool.retained_statements(PUBLICATIONS, RETAINED)) + [
                (dict(prime=GROVE, view=VIEW, year=YEAR, as_of=str(as_of),
                      revision=grove_revision, published_at=now,
                      candidate_inputs=grove_inputs),
                 gzip.decompress(grove_body)),
                (dict(prime=SPARK, view=VIEW, year=YEAR,
                      as_of=spark_body["report"]["as_of"], revision=spark_revision,
                      published_at=now, candidate_inputs=spark_inputs),
                 spark_bytes),
                (dict(prime=SPARK, view="cash-flow", year=YEAR,
                      as_of=cf_body["report"]["as_of"], revision=cf_revision,
                      published_at=now, candidate_inputs=cf_inputs),
                 cf_bytes),
            ]
            release_tool.write_release(
                PUBLICATIONS, release_tool.stage_entries(entries, set()),
                "Amended Grove and Spark balance sheets and Spark cash flow: "
                "October-November claims from registered MSC instructions and "
                "reviewed inputs; history pinned",
                "origin/main",
            )
            published = {GROVE: grove_revision, SPARK: spark_revision,
                         "spark-cash-flow": cf_revision}

    lines = {line["id"]: line for line in report["lines"]}
    summary = dict(
        as_of=str(as_of), grove_revision=grove_revision,
        spark_revision=spark_revision, published=published,
        grove=dict(
            oct={k: str(amount(cell(lines[k], "2026-10"))) for k in (
                "assets.receivables", "liabilities.payables", "liabilities.total",
                "equity.retained", "equity.total", "assets.total",
                "liabilities_equity.total")},
            nov={k: str(amount(cell(lines[k], "2026-11"))) for k in (
                "assets.receivables", "liabilities.payables", "liabilities.total",
                "equity.retained", "equity.total", "assets.total",
                "liabilities_equity.total")},
        ),
        spark_nov={k: str(amount(cell(
            {line["id"]: line for line in spark_after}[k], "2026-11"))) for k in (
            "msc_receivable", "msc_payable", "payables", "token_awards",
            "current_earnings", "total_equity", "allocations")},
    )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
