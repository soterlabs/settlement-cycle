"""Compare native job outputs with an external workbook, without filling gaps.

python scripts/check_accounting_reference_workbook.py --prime obex \
  --native-dir /tmp/native-accounting-port/obex --workbook PATH --output PATH
The workbook is a read-only benchmark. No provider calls or database writes.
"""

import argparse
import calendar
import gzip
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

from settle.revenue.entity.project import validate_month

ALIASES = {
    "gains (losses) on non-stable assets, net": "net gains on non-stable assets",
    "net increase (decrease) in cash and stablecoin balances": "net increase in cash and stablecoin balances",
    "dr (distribution rewards)": "distribution rewards (dr)",
    "ar (agent rate)": "agent rate (ar)",
    "gar (governance accessibility rewards)": "governance accessibility rewards (gar)",
    "net investment income after funding": "net interest income",
    "revenue from allocations": "allocation revenue",
    "investment income from allocations": "allocation revenue",
    "income from allocations": "allocation revenue",
    "sky funding interest, net": "base rate",
    "noninterest income": "noninterest revenue",
    "cash and stablecoin balances at the end of the month": "cash and cash equivalents",
}

# Semantic row mappings only. No expected amounts or inferred zeroes belong
# here; an absent native row remains an unmapped comparison control.
ROW_IDS = {
    "income": {
        "demand-side revenue": "statement.demand",
        "total noninterest expense": "statement.noninterest_expense",
    },
    "cash": {
        "expenses paid": "expenses-paid",
        "cash at the start of the month (measured)": "opening-cash",
        "cash at the end of the month (measured)": "measured-cash",
        "gap: measured change less the statement's net increase": "reconciliation-gap",
        "net change in usds drawn": "usds-drawn",
        "contributions from sky": "sky-contributions",
        "purchases of (proceeds from) investments": "investments",
        "cash received from external parties": "external-receipts",
    },
    "balance": {
        "cash": "assets.cash",
        "allocations": "assets.allocations",
        "receivable from sky": "assets.sky_receivable",
        "contributions from sky": "equity.capital",
        "debt to sky": "liabilities.sky",
        "total assets less total liabilities and equity": "balance-gap",
    },
}


def label(value):
    value = " ".join(value.strip().lower().split())
    return ALIASES.get(value, value)


def documents(root, prime):
    result = {}
    for path in sorted(root.glob("*.json*")):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt") as stream:
            doc = json.load(stream)
        if doc.get("schema_version") != "entity-month.v1":
            continue
        validate_month(doc)
        if doc["prime"] != prime or doc.get("accounting_reference"):
            raise ValueError("Comparison requires native documents for the requested prime")
        month = doc["cutoff"][:7]
        if month in result:
            raise ValueError("Ambiguous native month: select one cutoff per month")
        result[month] = doc
    if not result:
        raise ValueError("No native statement job outputs supplied")
    return result


def matching_rows(rows, kind, expected_label, *, prime=None, control_id=None):
    """Use a reviewed row identity to disambiguate duplicated presentation labels."""
    if prime == "grove" and control_id is not None:
        # Generated reference IDs identify the venue even where two pools have
        # the same caption. These are semantic mappings, never amount inputs.
        found = re.fullmatch(r"(L7|al)\.(E\d+)", control_id)
        if found and (found[1], kind) in {("L7", "income"), ("al", "balance")}:
            from settle.revenue.entity.project import combine
            from settle.revenue.financial_allocations import ALLOCATIONS
            from settle.revenue.financial_rwa import SPECS

            venue = found[2]
            mapping = {v.venue: "investment." + v.key for v in ALLOCATIONS["grove"]}
            mapping.update({v: key for v, key, *_ in SPECS})
            mapping.update(
                {"E21": "investment.offchain.gaclo", "E42": "investment.offchain.warehouse"}
            )
            wanted = (
                "assets.venue." + venue
                if kind == "balance"
                else mapping.get(venue, "investment.venue." + venue)
            )
            components = [r for r in rows if r["id"] == wanted]
            if kind == "income" and venue in {"E1", "E2", "E3", "E14"}:
                reward = (
                    "rewards.issuer.agora"
                    if venue == "E14"
                    else "rewards.lending." + wanted.removeprefix("investment.")
                )
                components += [r for r in rows if r["id"] == reward]
                if len(components) != 2:
                    return []  # Whole-venue controls also include the separately exposed rewards.
                return [
                    dict(
                        id="comparison:" + "+".join(r["id"] for r in components),
                        metric=combine([r["metric"] for r in components]),
                    )
                ]
            return components
    key = label(expected_label)
    wanted = ROW_IDS.get(kind, {}).get(key)
    by_id = [r for r in rows if r["id"] == wanted] if wanted else []
    return by_id or [r for r in rows if label(r["label"]) == key]


def check(prime, workbook, native_dir, tolerance=Decimal(".50")):
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError("Invalid comparison tolerance")
    native = documents(native_dir, prime)
    cells = []
    book = openpyxl.load_workbook(workbook, data_only=True, read_only=True)
    try:
        for kind, prefix in [
            ("income", "Income Statement"),
            ("cash", "Cash Flow Statement"),
            ("balance", "Balance Sheet"),
        ]:
            tab = book[prefix + " - " + prime.capitalize()]
            rows = list(tab.values)
            columns = {
                n: v.date()
                for n, v in enumerate(rows[1])
                if isinstance(v, datetime) and v.year == 2026
            }
            if not columns:
                raise ValueError("No 2026 benchmark columns")
            for col, period in columns.items():
                month = period.strftime("%Y-%m")
                doc = native.get(month)
                for number, row in enumerate(rows[2:], start=3):
                    if (
                        len(row) <= col
                        or len(row) < 2
                        or not isinstance(row[1], str)
                        or not isinstance(row[col], (int, float))
                    ):
                        continue
                    expected = Decimal(str(row[col]))
                    if not expected.is_finite():
                        raise ValueError("Nonfinite benchmark cell")
                    matches = matching_rows((doc or {}).get(kind, []), kind, row[1], prime=prime)
                    metric = matches[0]["metric"] if len(matches) == 1 else {}
                    actual = metric.get("value")
                    end = period.replace(
                        day=calendar.monthrange(period.year, period.month)[1]
                    ).isoformat()
                    status = (
                        "missing_publication"
                        if not doc
                        else "incomplete_period"
                        if doc["cutoff"] != end
                        else "unmapped_row"
                        if not matches
                        else "ambiguous_row"
                        if len(matches) != 1
                        else "missing_input"
                        if actual is None or metric.get("status") != "available"
                        else "match"
                        if abs(Decimal(actual) - expected) <= tolerance
                        else "different"
                    )
                    cells.append(
                        dict(
                            statement=kind,
                            month=month,
                            cell=f"{tab.title}!R{number}C{col + 1}",
                            label=row[1].strip(),
                            row_id=matches[0]["id"] if len(matches) == 1 else None,
                            expected=str(expected),
                            actual=actual,
                            known_portion=metric.get("known_value"),
                            difference=str(Decimal(actual) - expected)
                            if actual is not None
                            else None,
                            status=status,
                            reason=metric.get("reason"),
                        )
                    )
    finally:
        book.close()
    if not cells:
        raise ValueError("No benchmark cells compared")
    counts = {
        status: sum(c["status"] == status for c in cells)
        for status in sorted({c["status"] for c in cells})
    }
    return dict(
        schema_version="native-workbook-comparison.v1",
        prime=prime,
        workbook_sha256=hashlib.sha256(workbook.read_bytes()).hexdigest(),
        tolerance_usd=str(tolerance),
        native_document_hashes={
            m: hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()
            for m, d in native.items()
        },
        counts=counts,
        cells=cells,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prime", required=True)
    parser.add_argument("--workbook", required=True, type=Path)
    parser.add_argument("--native-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fail-on-gaps", action="store_true")
    args = parser.parse_args()
    report = check(args.prime, args.workbook, args.native_dir)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "cells"}, indent=2))
    if args.fail_on_gaps and any(k != "match" and n for k, n in report["counts"].items()):
        raise SystemExit(1)
