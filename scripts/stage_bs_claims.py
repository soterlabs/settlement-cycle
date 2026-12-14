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
from decimal import Decimal as D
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
}


def claim_cell(entry):
    return {
        "unit": "USD",
        "basis": "claims:" + entry["basis"],
        "value": entry["value"],
        "reason": None,
        "status": "available",
        "quality": entry["quality"],
        "known_value": None,
        "recognition": "closing_balance",
        "source_paths": ["scripts/bs_claims_2026.json", entry["source"]],
        "source_refs": [],
    }


def roll_cell(value, quality, basis, sources):
    return {
        "unit": "USD", "basis": basis, "value": str(value), "reason": None,
        "status": "available", "quality": quality, "known_value": None,
        "recognition": "closing_balance", "source_paths": sources, "source_refs": [],
    }


def amount(cell):
    value = cell.get("value")
    if value is None:
        value = cell.get("known_value")
    return D(value) if value is not None else D(0)


def bump(cell, delta):
    """Move a partially-sourced aggregate by delta, keeping its status."""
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

    for month in AMEND_MONTHS:
        entries = claims[GROVE][month]
        for row_id, entry in entries.items():
            if row_id not in lines:
                raise SystemExit(f"claims reference unknown grove row: {row_id}")
            set_cell(lines[row_id], month, claim_cell(entry))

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
             roll["net_income"][month]["source"]]))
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
    return report


def amend_spark(body, claims):
    report = body["report"]
    lines = {line["id"]: line for line in report["lines"]}
    entries = claims[SPARK]["2026-11"]
    new_venue = entries.pop("position.S73")
    for row_id, entry in entries.items():
        if row_id not in lines:
            raise SystemExit(f"claims reference unknown spark row: {row_id}")
        set_cell(lines[row_id], "2026-11", claim_cell(entry))

    months = [p["key"] for p in report["periods"]]
    template = next(line for line in report["lines"] if line["id"] == "position.S72")
    position = {
        "id": "position.S73", "label": new_venue["label"], "parent": new_venue["parent"],
        "depth": template["depth"], "kind": template.get("kind"),
        "components": [], "aggregation": template.get("aggregation", "last"),
        "values": {m: claim_cell(new_venue) if m == "2026-11" else {
            "unit": "USD", "basis": "claims:" + new_venue["basis"], "value": None,
            "reason": "Venue not deployed before November", "status": "unavailable",
            "quality": new_venue["quality"], "known_value": None,
            "recognition": "closing_balance", "source_paths": ["scripts/bs_claims_2026.json"],
            "source_refs": []} for m in months},
    }
    position["total"] = deepcopy(position["values"]["2026-11"])
    report["lines"].insert(
        report["lines"].index(template) + 1, position)

    reward = [cell(lines[f"reward_receivable.{k}"], "2026-11") for k in ("S67", "S68", "S69")]
    set_cell(lines["reward_receivables"], "2026-11", combine(reward))
    set_cell(lines["reward_advances"], "2026-11", combine(
        [cell(lines[f"reward_advance.{k}"], "2026-11") for k in ("S67", "S68", "S69")]))
    morpho = combine([cell(lines["allocations.morpho"], "2026-11"),
                      cell(position, "2026-11")])
    set_cell(lines["allocations.morpho"], "2026-11", morpho)
    bump(cell(lines["allocations"], "2026-11"), amount(cell(position, "2026-11")))
    bump(cell(lines["total_assets"], "2026-11"), amount(cell(position, "2026-11"))
         + amount(cell(lines["msc_receivable"], "2026-11")))
    bump(cell(lines["total_liabilities"], "2026-11"),
         amount(cell(lines["msc_payable"], "2026-11")) + amount(cell(lines["payables"], "2026-11")))
    set_cell(lines["total_equity"], "2026-11", combine(
        [cell(lines[k], "2026-11") for k in (
            "contributed_capital", "funds_from_offchain", "opening_earnings",
            "current_earnings", "opening_capital", "token_awards", "buybacks_equity")]))
    liability_equity = cell(lines["liabilities_equity"], "2026-11")
    bump(liability_equity, amount(cell(lines["total_liabilities"], "2026-11"))
         + amount(cell(lines["total_equity"], "2026-11")) - amount(liability_equity))
    return body


SPARK_CF_NOV_ROWS = {
    "token-incentives", "funds-from-offchain", "net-financing", "net-cash-change",
    "closing-cash", "reconciliation-gap", "cumulative-gap",
}


def amend_spark_cash_flow(body, claims):
    """Fill only cash-flow rows derivable without classification: the November
    token-incentive add-back from the income statement and the +90,000
    off-chain funding increment. Statement-side aggregates move by exactly the
    increment; measured rows stay untouched and the gap absorbs it."""
    report = body["report"]
    lines = {line["id"]: line for line in report["lines"]}
    entries = claims["spark_cash_flow"]["2026-11"]
    for row_id, entry in entries.items():
        if row_id not in lines:
            raise SystemExit(f"claims reference unknown spark cash-flow row: {row_id}")
        set_cell(lines[row_id], "2026-11", claim_cell(entry))
    inflow = amount(claim_cell(entries["funds-from-offchain"]))
    for row_id, sign in (
        ("net-financing", 1), ("net-cash-change", 1), ("closing-cash", 1),
        ("reconciliation-gap", -1), ("cumulative-gap", -1),
    ):
        bump(cell(lines[row_id], "2026-11"), sign * inflow)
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
        grove_revision, grove_body = candidates.project(
            report, GROVE, YEAR, VIEW, as_of)

        spark_row = next(r for r in grove_pins.release_manifest(
            PUBLICATIONS, release_key)["statements"]
            if (r["prime"], r["view"]) == (SPARK, VIEW))
        spark_path = PUBLICATIONS / "statements" / f"{spark_row['revision']}.json"
        spark_body = json.loads(spark_path.read_bytes())
        spark_before = deepcopy(spark_body["report"]["lines"])
        spark_body = amend_spark(spark_body, deepcopy(CLAIMS))
        spark_after = spark_body["report"]["lines"]

        old, new = diff_months(spark_before, spark_after,
                               {f"2026-{m:02d}" for m in range(1, 11)} | {"2026-12"})
        # New lines legitimately carry unavailable cells in every month; only
        # changes to rows that already existed are history violations.
        if any(old[k] != new[k] for k in old.keys() & new.keys()) or any(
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
        if old != new:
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
