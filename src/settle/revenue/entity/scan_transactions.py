"""Capture monthly reporting discovery, independently of financial publication.

python -m settle.revenue.entity.scan_transactions --prime grove \
 --from 2026-01-01 --to 2026-12-09 --output-dir /tmp/new-scan --record
"""

import argparse
import gzip
import json
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

from ...extract.input_cache import revenue_input_scope
from ...store.db import connect
from ..cash_flow.job import month_dates
from ..verification import digest
from . import transaction_scan
from .config import SUPPORTED, load

DDL = """CREATE TABLE IF NOT EXISTS reporting_transaction_scans (
 revision_id text PRIMARY KEY, prime text NOT NULL, cutoff date NOT NULL,
 document jsonb NOT NULL, document_hash text NOT NULL, code_version text NOT NULL,
 captured_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS reporting_transaction_scans_latest
 ON reporting_transaction_scans(prime,cutoff,captured_at DESC);"""


def record(conn, document, code):
    from psycopg.types.json import Jsonb

    transaction_scan.validate(document)
    hashed = digest(document)
    revision = digest(dict(document_hash=hashed, code_version=code))
    conn.execute(
        """INSERT INTO reporting_transaction_scans
        (revision_id,prime,cutoff,document,document_hash,code_version)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (revision, document["prime"], document["cutoff"], Jsonb(document), hashed, code),
    )
    stored = conn.execute(
        "SELECT document,document_hash FROM reporting_transaction_scans WHERE revision_id=%s",
        (revision,),
    ).fetchone()
    if stored[1] != hashed or digest(stored[0]) != hashed:
        raise ValueError("Stored discovery hash differs")
    return revision


@revenue_input_scope
def capture(config, cutoff, *, as_of):
    if as_of != cutoff:
        raise ValueError("Discovery input cutoff differs")
    return transaction_scan.collect(config, cutoff)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prime", choices=("spark", *SUPPORTED), required=True)
    p.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    p.add_argument(
        "--to",
        dest="end",
        type=date.fromisoformat,
        default=datetime.now(UTC).date() - timedelta(days=1),
    )
    p.add_argument("--env-file")
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument(
        "--record",
        action="store_true",
        help="Store discovery evidence only; never publish financial statements",
    )
    a = p.parse_args()
    if a.start.day != 1 or a.start > a.end or a.end >= datetime.now(UTC).date():
        p.error("Use a first-of-month start and completed UTC dates")
    if a.output_dir.exists() and any(a.output_dir.iterdir()):
        p.error("Use an empty output directory per scan")
    a.output_dir.mkdir(parents=True, exist_ok=True)
    load_dotenv(a.env_file)
    os.environ.setdefault("SETTLE_REQUIRE_POSTGRES", "1")
    if a.prime == "spark":
        from ..cash_flow.config import load as spark_config

        config = {**spark_config(), "prime": "spark"}
    else:
        config = load(a.prime)
    code = os.environ.get("RAILWAY_GIT_COMMIT_SHA") or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip()
    failed = False
    for cutoff in month_dates(a.start, a.end):
        try:
            report = capture(config, cutoff, as_of=cutoff)
            if a.record:
                with connect(autocommit=True) as conn:
                    conn.execute(DDL)
                    record(conn, report, code)
            with gzip.open(a.output_dir / (str(cutoff) + ".json.gz"), "wt") as f:
                json.dump(report, f)
            print(
                json.dumps(dict(prime=a.prime, cutoff=str(cutoff), **report["summary"])), flush=True
            )
            failed |= report["summary"]["status"] != "available"
        except Exception as exc:
            # Never log provider error strings, environment values or RPC URLs.
            print(
                json.dumps(
                    dict(
                        prime=a.prime,
                        cutoff=str(cutoff),
                        status="failed",
                        error_type=type(exc).__name__,
                    )
                ),
                flush=True,
            )
            failed = True
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
