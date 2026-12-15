"""Import the Sky Core workbook snapshots into the reporting store.

Run by hand when the operator's workbook updates (PRD §6.3; no schedule in
phase 1). Idempotent: unchanged months publish nothing new; corrections
append new month revisions. ``--dry-run --output-dir PATH`` writes the
month documents as JSON for review without touching Postgres.

    python -m settle.revenue.sky_core.job [--dry-run --output-dir PATH]
        [--kind income|balance|all] [--months 2026-11,2026-10]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from contextlib import ExitStack
from pathlib import Path

from .importer import import_statement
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
    published = 0
    failures = 0
    with ExitStack() as stack:
        conn = None
        if not dry_run:
            from settle.store.db import connect

            conn = stack.enter_context(connect())
            # The dedicated session releases the advisory lock on close, even on failure.
            conn.execute("SELECT pg_advisory_lock(%s)", (_lock_key(),))
            conn.execute(store.DDL)

        for kind in kinds:
            months = [m for _, m in sheets[kind].months]
            if only_months:
                months = [m for m in months if m in only_months]
            for month in months:
                try:
                    doc = import_statement(sheets, kind, month)
                except ValueError as exc:
                    failures += 1
                    print(json.dumps({"kind": kind, "month": month, "status": "failed", "error": str(exc)}))
                    if conn is not None:
                        store.attempt(conn, kind, month, "failed", "bridge", None)
                        conn.commit()
                    continue
                if dry_run:
                    if output_dir:
                        output_dir.mkdir(parents=True, exist_ok=True)
                        path = output_dir / f"{kind}-{month}.json"
                        path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
                    print(json.dumps({"kind": kind, "month": month, "status": "imported", "dry_run": True}))
                    continue
                revision = store.publish(conn, doc, code)
                store.attempt(conn, kind, month, "succeeded", None, revision)
                conn.commit()
                published += 1
                print(json.dumps({"kind": kind, "month": month, "status": "published", "revision": revision}))
        if not sheets["cash_flow"].months:
            print(json.dumps({"kind": "cash_flow", "status": "placeholder", "note": "sheet not written yet (SC-001, SC-002)"}))
    print(json.dumps({"summary": {"published": published, "failed": failures, "dry_run": dry_run}}))
    return 1 if failures else 0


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
