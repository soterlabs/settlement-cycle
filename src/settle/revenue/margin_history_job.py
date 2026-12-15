"""Restartable closed-month reporting replay. No settlement writes."""

import argparse
import gzip
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import localcontext
from pathlib import Path
from time import sleep

from dotenv import load_dotenv

from ..store.db import connect
from . import balance_sheet_store
from . import margin_balances as model
from . import margin_history as history
from .margin_balance_job import atomic_json
from .verification import digest


def inputs(conn, prime, month):
    days = model.days(month)
    if days[-1] >= date.today().isoformat():
        raise ValueError("Month still open")
    records = conn.execute(
        """SELECT DISTINCT ON(cutoff) cutoff,closing_pins,revision_id,
      result->'venue_views'->'reporting',result->'venue_breakdown',result->'display_only_breakdown',
      result->'period'->>'end'
      FROM revenue_results WHERE prime=%s AND cutoff BETWEEN %s AND %s
      ORDER BY cutoff,publication_order DESC""",
        (prime, days[0], days[-1]),
    ).fetchall()
    sources = {}
    for day, pins, revision, views, venues, extra, end in records:
        if str(day) != end or not pins.get("ethereum"):
            raise ValueError("Revenue cutoff differs")
        sources[end] = dict(prime=prime, date=end, pins=pins, revision=revision)
        if prime != "spark":
            sources[end].update(views=views, legacy=venues + extra if views is None else [])
    if list(sources) != days:
        raise ValueError("Missing daily sources")
    retained = {}
    if prime == "spark":
        ids = conn.execute(
            """SELECT DISTINCT ON(cutoff) revision_id FROM reporting_balance_sheet_snapshots
            WHERE prime='spark' AND cutoff BETWEEN %s AND %s
            AND document->'accounting'->>'schema_version'='spark-bs-accounting.v2'
            ORDER BY cutoff,publication_order DESC""",
            (days[0], days[-1]),
        ).fetchall()
        retained = {
            r["cutoff"]: r["document"]
            for r in balance_sheet_store.year_rows(conn, 2026, revisions=[i[0] for i in ids])
        }
        if days[-1] not in retained or "anchorage_principal" not in retained[days[-1]]:
            raise ValueError("Missing verified month-end Anchorage event ledger")
        facility = retained[days[-1]]["anchorage_principal"]
        for day, source in sources.items():
            source["facility_hash"] = digest(facility)
            source["retained_hash"] = retained.get(day, {}).get("proof_hash")
    return sources, retained


def capture(source, retained):
    with localcontext() as ctx:
        ctx.prec = 100
        if source["prime"] == "spark":
            return history.spark_evidence(
                source, retained.get(source["date"]), retained[max(retained)]["anchorage_principal"]
            )
        return history.entity_evidence(source)


def should_capture(current, upgrade_from):
    if upgrade_from is None:
        return current is None
    if (
        not current
        or current["revision_id"] != upgrade_from
        or current["document"]["schema_version"] != model.POLICY
    ):
        raise ValueError("Upgrade requires the current v1 balance revision")
    return True


def run(prime, month, cache, workers, publish, *, upgrade_from=None):
    if prime not in history.PRIMES or not "2026-09" <= month <= "2026-11":
        raise ValueError("Unsupported margin history")
    with connect(autocommit=True) as conn:
        if not should_capture(model.read(conn, month, prime=prime), upgrade_from):
            print(prime, month, "already published", flush=True)
            return
        sources, retained = inputs(conn, prime, month)
    code = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    folder = Path(cache) / code / prime / month
    folder.mkdir(parents=True, exist_ok=True)

    def process(day):
        path = folder / (day + ".json.gz")
        for attempt in range(3):
            try:
                raw = None
                if not attempt and path.exists():
                    with gzip.open(path, "rt") as f:
                        checkpoint = json.load(f)
                        if digest(checkpoint["raw"]) == checkpoint["hash"]:
                            raw = checkpoint["raw"]
                if not raw or raw["source"] != sources[day]:
                    raw = capture(sources[day], retained)
                row = history.derive(raw)
                atomic_json(path, {"raw": raw, "hash": row["evidence_hash"]})
                print(prime, day, "verified", flush=True)
                return raw, row
            except Exception as exc:
                print(prime, day, "attempt", attempt + 1, type(exc).__name__, flush=True)
                if attempt == 2:
                    raise
                sleep(2**attempt)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(process, sources))
    doc = history.build(prime, month, [v for _, v in results])
    evidence = {v["date"]: raw for raw, v in results}
    if publish:
        with connect(autocommit=True) as conn, conn.transaction():
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))", ("margins:" + prime + month,)
            )
            if not should_capture(model.read(conn, month, prime=prime), upgrade_from):
                return
            revision = model.publish(conn, doc, code, evidence)
            if model.read(conn, month, revision, prime=prime)["document"] != doc:
                raise ValueError("Stored averages differ")
            print(prime, month, revision, flush=True)
    print(prime, month, doc["average_allocated_assets"], doc["average_funding"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prime", choices=history.PRIMES, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=3)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument(
        "--upgrade-from", help="Append a v2 snapshot only if this v1 revision is still current"
    )
    args = parser.parse_args()
    load_dotenv()
    run(
        args.prime,
        args.month,
        args.cache_dir,
        args.workers,
        args.publish,
        upgrade_from=args.upgrade_from,
    )


if __name__ == "__main__":
    main()
