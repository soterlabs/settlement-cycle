"""Persist daily monitoring evidence. No settlement/revenue results are modified.

python -m settle.monitoring.worker --from 2026-11-01 --to 2026-11-30
python -m settle.monitoring.worker --prime grove  # yesterday UTC
"""

import argparse
import hashlib
import json
import logging
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

from ..revenue import store as revenue_store
from ..revenue.verification import PRIMES, digest
from ..store.db import connect
from . import store
from .checks import evaluate, validate_evidence
from .collect import COLLECTOR_VERSION, ROOT, collect, configuration

log = logging.getLogger(__name__)


def run_day(prime, cutoff, *, refresh_capture=False, collector=collect):
    if prime not in PRIMES or cutoff >= datetime.now(UTC).date():
        raise ValueError("Select a known prime and completed UTC day")
    lock = int.from_bytes(
        hashlib.sha256(f"monitoring:{prime}".encode()).digest()[:8], "big", signed=True
    )
    with connect(autocommit=True) as conn:
        store.apply_schema(conn)
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (lock,)).fetchone()[0]:
            return {"prime": prime, "cutoff": str(cutoff), "status": "already_running"}
        attempt_id = conn.execute(
            "INSERT INTO monitoring_attempts(prime,cutoff,status) VALUES (%s,%s,'running') RETURNING id",
            (prime, cutoff),
        ).fetchone()[0]
        try:
            # The lock proves older unfinished attempts no longer have an owner.
            conn.execute(
                "UPDATE monitoring_attempts SET status='abandoned',finished_at=now() "
                "WHERE prime=%s AND status='running' AND id<>%s",
                (prime, attempt_id),
            )
            existing = store.read(conn, prime, cutoff)
            _, config_hash = configuration(prime)
            capture = existing["raw_capture"] if existing else None
            if (
                refresh_capture
                or not capture
                or capture.get("collector_version") != COLLECTOR_VERSION
                or not capture["complete"]
                or capture["configuration_hash"] != config_hash
                or any(
                    r.get("closing_raw") is None or r.get("opening_raw") is None
                    for r in capture["cash"]
                )
            ):
                capture = collector(prime, cutoff)
            accounting = store.evidence(conn, prime, cutoff)
            if accounting:
                validate_evidence(accounting, prime, cutoff, capture)
            source = revenue_store.read(conn, prime, cutoff=cutoff)
            context = None
            if source:
                result = source["result"]
                context = {
                    "revision": source["revision_id"],
                    "result_hash": source["result_hash"],
                    "opening_pins": source["opening_pins"],
                    "closing_pins": source["closing_pins"],
                    "venue_views": result.get("venue_views"),
                    "sky_revenue": result.get("sky_revenue"),
                    "sde_revenue": result.get("sde_revenue"),
                }
            code = (
                os.environ.get("RAILWAY_GIT_COMMIT_SHA")
                or os.environ.get("GITHUB_SHA")
                or (
                    subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                    ).strip()
                    if (ROOT / ".git").exists()
                    else "deployed"
                )
            )
            doc = {
                "schema_version": "monitoring.v1",
                "policy_version": "alm-daily.v1",
                "prime": prime,
                "cutoff": str(cutoff),
                "code_version": code,
                "configuration_hash": capture["configuration_hash"],
                "capture_hash": digest(capture),
                "accounting_revision": digest(accounting) if accounting else None,
                "coverage": {
                    k: capture[k] for k in ("wallets", "pins", "complete", "errors", "scope")
                },
                "source_context": context,
                "sections": evaluate(capture, accounting),
            }
            # Atomic publication and attempt completion; raw data stays available for later classification.
            with conn.transaction():
                revision = store.publish(conn, doc, capture)
                conn.execute(
                    "UPDATE monitoring_attempts SET status=%s,finished_at=now(),revision=%s WHERE id=%s",
                    ("complete" if capture["complete"] else "incomplete", revision, attempt_id),
                )
            statuses = {k: v["status"] for k, v in doc["sections"].items()}
            return {
                "prime": prime,
                "cutoff": str(cutoff),
                "status": "published" if capture["complete"] else "incomplete",
                "revision": revision,
                "checks": statuses,
            }
        except Exception as exc:
            conn.execute(
                "UPDATE monitoring_attempts SET status='failed',finished_at=now(),error_type=%s WHERE id=%s",
                (type(exc).__name__, attempt_id),
            )
            raise
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (lock,))


def import_evidence(path):
    doc = json.loads(Path(path).read_text())
    prime, cutoff = doc["prime"], date.fromisoformat(doc["cutoff"])
    if prime not in PRIMES:
        raise ValueError("Unknown prime")
    with connect() as conn:
        store.apply_schema(conn)
        saved = store.read(conn, prime, cutoff)
        if not saved:
            raise ValueError("Capture this day before importing accounting witnesses")
        validate_evidence(doc, prime, cutoff, saved["raw_capture"])
        conn.execute(
            "INSERT INTO monitoring_accounting_evidence(revision,prime,cutoff,document) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (digest(doc), prime, cutoff, Jsonb(doc)),
        )
        conn.commit()
    return prime, cutoff


def main():
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prime", action="append", choices=PRIMES)
    parser.add_argument("--from", dest="start", type=date.fromisoformat)
    parser.add_argument("--to", dest="end", type=date.fromisoformat)
    parser.add_argument("--refresh-capture", action="store_true")
    parser.add_argument("--import-evidence", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.import_evidence:
        prime, cutoff = import_evidence(args.import_evidence)
        report = run_day(prime, cutoff)
        print(json.dumps(report), flush=True)
        if report["status"] != "published":
            raise SystemExit(1)
        return
    if bool(args.start) != bool(args.end):
        parser.error("--from and --to must be supplied together")
    first = args.start or datetime.now(UTC).date() - timedelta(days=1)
    last = args.end or first
    if first > last or (last - first).days >= 90 or last >= datetime.now(UTC).date():
        parser.error("Select 1-90 completed UTC days")
    failures = 0
    for prime in args.prime or PRIMES:
        for n in range((last - first).days + 1):
            cutoff = first + timedelta(days=n)
            try:
                report = run_day(prime, cutoff, refresh_capture=args.refresh_capture)
                if report["status"] != "published":
                    failures += 1
            except Exception as exc:
                failures += 1
                report = {
                    "prime": prime,
                    "cutoff": str(cutoff),
                    "status": "failed",
                    "error_type": type(exc).__name__,
                }
            print(json.dumps(report), flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
