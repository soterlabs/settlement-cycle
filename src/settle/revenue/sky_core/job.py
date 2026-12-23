"""Import the Sky Core workbook snapshots into the reporting store.

Run by hand when the operator's workbook updates (PRD §6.3; no schedule in
phase 1). Idempotent: unchanged months publish nothing new; corrections
append new month revisions. ``--dry-run --output-dir PATH`` writes the
month documents as JSON for review without touching Postgres.

    python -m settle.revenue.sky_core.job [--dry-run --output-dir PATH]
        [--kind income|balance|cash_flow|all] [--months 2026-11,2026-10]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from decimal import Decimal
from pathlib import Path

from .importer import BRIDGE_LIMIT, import_statement
from .parse import load_sheet

_log = logging.getLogger("settle.sky_core")

KINDS = ("income", "balance", "cash_flow")


def code_version() -> str:
    from settle import __version__

    sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA") or os.environ.get("GITHUB_SHA")
    return f"{__version__}+{sha[:12]}" if sha else __version__


def months_arg(value: str | None) -> list[str] | None:
    if not value:
        return None
    months = [m.strip() for m in value.split(",") if m.strip()]
    for m in months:
        if len(m) != 7 or m[4] != "-" or not m[:4].isdigit() or m[5:] not in {f"{i:02}" for i in range(1, 13)}:
            raise ValueError(f"Bad month {m!r}; use YYYY-MM")
    return months


def run(*, dry_run: bool = False, output_dir: Path | None = None, kinds: tuple[str, ...] = KINDS,
        only_months: list[str] | None = None) -> int:
    from . import store

    sheets = {kind: load_sheet(kind) for kind in KINDS}
    code = code_version()
    docs = {}
    failures = []
    for kind, sheet in sheets.items():
        for _, month in sheet.months:
            try:
                doc = import_statement(sheets, kind, month)
                store.validate_month(doc)
                docs[kind, month] = doc
            except ValueError as exc:
                failures.append((kind, month, str(exc)))
    if not failures:
        _check_statements(docs)
    selected = {k: d for k, d in docs.items() if k[0] in kinds and (not only_months or k[1] in only_months)}
    revisions = {}
    if not dry_run:
        from settle.store.db import connect

        with connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_lock_key(),))
            conn.execute(store.DDL)
            if failures:
                for kind, month, _ in failures:
                    store.attempt(conn, kind, month, "failed", "bridge", None)
            else:
                if len(selected) != len(docs):
                    _check_retained(conn, docs, selected)
                for (kind, month), doc in selected.items():
                    revision = store.publish(conn, doc, code)
                    store.attempt(conn, kind, month, "succeeded", None, revision)
                    revisions[kind, month] = revision
            # One transaction for the whole release, including all three statements.
            conn.commit()

    for kind, month, error in failures:
        print(json.dumps({"kind": kind, "month": month, "status": "failed", "error": error}))
    if not failures:
        for (kind, month), doc in selected.items():
            if dry_run:
                if output_dir:
                    output_dir.mkdir(parents=True, exist_ok=True)
                    path = output_dir / f"{kind}-{month}.json"
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({"kind": kind, "month": month, "status": "imported", "dry_run": True}))
            else:
                print(json.dumps({"kind": kind, "month": month, "status": "published", "revision": revisions[kind, month]}))
    print(json.dumps({"summary": {"published": len(revisions), "failed": len(failures), "dry_run": dry_run}}))
    return int(bool(failures))


def _check_retained(conn, docs, selected):
    """Filtered repairs cannot combine different workbook versions."""
    from ..verification import digest

    rows = conn.execute("""
        SELECT DISTINCT ON (kind, month) kind, to_char(month, 'YYYY-MM'), document_hash
        FROM reporting_sky_core_months ORDER BY kind, month, publication_order DESC
    """).fetchall()
    for kind, month, stored in rows:
        key = (kind, month)
        if key not in selected and (key not in docs or digest(docs[key]) != stored):
            raise ValueError(f"{kind} {month} would retain a different release. Publish the entire workbook.")


def _check_statements(docs):
    """Verify the actual published lines independently of the workbook formulas."""
    def value(kind, month, ident):
        doc = docs.get((kind, month), {})
        for row in doc.get("rows", []):
            if row["id"] == ident:
                metric = row["metric"] or {}
                return Decimal(metric["value"]) if metric.get("value") is not None else None
        raise ValueError(f"Missing {month} {ident}")

    previous = Decimal(0)
    for month in sorted({m for _, m in docs}):
        cash = value("balance", month, "balance.assets.cash")
        movement = cash - previous if cash is not None and previous is not None else None
        previous = cash
        for ident, expected in (
            ("cashflow.operating_activities.net_income", value("income", month, "income.net_income")),
            ("cashflow.net_increase_decrease_in_capital_and_stablecoin_balances.cash", movement),
        ):
            actual = value("cash_flow", month, ident)
            if actual != expected and (actual is None or expected is None or abs(actual - expected) > BRIDGE_LIMIT):
                raise ValueError(f"{month} {ident}: {actual} differs from {expected}")


def _lock_key() -> int:
    return int.from_bytes(hashlib.sha256(b"sky-core-import").digest()[:8], "big", signed=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import Sky Core workbook months into the reporting store")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--kind", choices=[*KINDS, "all"], default="all")
    ap.add_argument("--months", help="comma-separated YYYY-MM filter")
    args = ap.parse_args(argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    kinds = KINDS if args.kind == "all" else (args.kind,)
    try:
        only = months_arg(args.months)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return run(dry_run=args.dry_run, output_dir=args.output_dir, kinds=kinds, only_months=only)


if __name__ == "__main__":
    raise SystemExit(main())
