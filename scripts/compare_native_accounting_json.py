"""Offline comparison with external generated controls; never a publisher input.

This command does not import/run accounting-reference, access providers, or write
the database. The caller supplies its generated JSON as an external benchmark.
Only its small sum/signed-reference notation is evaluated, with no Python eval.
"""

import argparse
import calendar
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from check_accounting_reference_workbook import documents, matching_rows

KINDS = {
    "income": "income_statement",
    "cash": "cash_flow",
    "balance": "balance_sheet",
}


def controls(source):
    sections = {
        kind: source.get(name, source.get("cash_flow_statement", {}) if kind == "cash" else {})
        for kind, name in KINDS.items()
    }
    rows = {kind: {r["id"]: r for r in section["rows"]} for kind, section in sections.items()}
    if any(len(rows[kind]) != len(section["rows"]) for kind, section in sections.items()):
        raise ValueError("Duplicate external control row")
    months = sorted(
        {
            m
            for group in rows.values()
            for r in group.values()
            for m in (r.get("values") or r.get("cells") or {})
            if re.fullmatch(r"2026-(?:0[1-9]|1[0-2])", m)
        }
    )

    def value(kind, key, month, trail=()):
        identity = kind, key, month
        if identity in trail:
            raise ValueError("Cyclic external comparison formula")
        row = rows[kind].get(key)
        if row is None:
            if kind != "income" and key in rows["income"]:
                return value("income", key, month, (*trail, identity))
            raise ValueError("Missing external formula operand")
        observed = (row.get("values") or row.get("cells") or {}).get(month)
        if isinstance(observed, dict):
            observed = observed.get("value")
        if observed is not None:
            try:
                result = Decimal(str(observed))
            except InvalidOperation:
                # Reference flags such as "good" and "n/a" are not amounts.
                return None
            if not result.is_finite():
                raise ValueError("Nonfinite external control")
            return result
        formula = row.get("formula")
        if not formula:
            return None
        refs = []
        if formula.startswith("sum:"):
            refs = [(1, key) for key in formula[4:].split(",")]
        elif formula.startswith("xtab:"):
            return value("income", formula[5:], month, (*trail, identity))
        elif formula.startswith("expr:"):
            expr = formula[5:]
            if not re.fullmatch(r"[+-]?\{[^{}]+\}(?:[+-]\{[^{}]+\})*", expr):
                raise ValueError("Unsupported external comparison expression")
            refs = [
                (-1 if sign == "-" else 1, key)
                for sign, key in re.findall(r"([+-]?)\{([^{}]+)\}", expr)
            ]
        else:
            raise ValueError("Unsupported external comparison formula")
        parts = [(sign, value(kind, key, month, (*trail, identity))) for sign, key in refs]
        return (
            sum((sign * v for sign, v in parts), Decimal(0))
            if all(v is not None for _, v in parts)
            else None
        )

    return [
        dict(kind=kind, id=key, label=row["label"], month=month, expected=expected)
        for kind, group in rows.items()
        for key, row in group.items()
        for month in months
        if (expected := value(kind, key, month)) is not None
    ]


def compare(prime, source_path, native_dir, source_commit, tolerance=Decimal(".50")):
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("Full external source commit required")
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError("Invalid comparison tolerance")
    native = documents(native_dir, prime)
    raw = source_path.read_bytes()
    cells = []
    for control in controls(json.loads(raw)):
        kind, month = control["kind"], control["month"]
        doc = native.get(month)
        matches = matching_rows(
            (doc or {}).get(kind, []),
            kind,
            control["label"],
            prime=prime,
            control_id=control["id"],
        )
        metric = matches[0]["metric"] if len(matches) == 1 else {}
        actual = metric.get("value")
        y, m = map(int, month.split("-"))
        end = f"{month}-{calendar.monthrange(y, m)[1]:02}"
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
            if abs(Decimal(actual) - control["expected"]) <= tolerance
            else "different"
        )
        cells.append(
            {
                **control,
                "expected": str(control["expected"]),
                "actual": actual,
                "native_row": matches[0]["id"] if len(matches) == 1 else None,
                "known_portion": metric.get("known_value"),
                "status": status,
                "difference": str(Decimal(actual) - control["expected"])
                if actual is not None
                else None,
            }
        )
    return dict(
        schema_version="native-reference-comparison.v1",
        prime=prime,
        source_commit=source_commit,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        tolerance_usd=str(tolerance),
        native_document_cutoffs={m: d["cutoff"] for m, d in native.items()},
        counts={
            status: sum(c["status"] == status for c in cells)
            for status in sorted({c["status"] for c in cells})
        },
        cells=cells,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prime", required=True)
    parser.add_argument("--reference-json", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--native-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = compare(args.prime, args.reference_json, args.native_dir, args.source_commit)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "cells"}, indent=2))
