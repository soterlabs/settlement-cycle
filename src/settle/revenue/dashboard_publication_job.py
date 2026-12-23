"""Publish lightweight dashboard reports from retained inputs only."""

import argparse
import asyncio
import gzip
import json
import os
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta

import httpx
from dotenv import load_dotenv

from ..api.app import create_app
from ..store.db import connect
from . import dashboard_publications as store
from . import statement_layout
from .reporting_expenses import snapshot
from .verification import PRIMES


async def refresh(conn, client, prime, view, as_of, code, force=False):
    key = f"reporting-dashboard:{prime}:{store.YEAR}:{view}"
    if not conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (key,)).fetchone()[0]:
        return "busy", None
    try:
        expense_revision = (
            snapshot(prime, store.YEAR)["revision_id"]
            if (prime, view) == ("spark", "income")
            else None
        )
        expected = store.fingerprint(conn, prime, view, as_of, code, expense_revision)
        previous = store.read(conn, prime, store.YEAR, view)
        if previous and previous["as_of"] > as_of:
            return "historical", previous["revision"]
        if not force and previous and previous["inputs"] == expected:
            return "unchanged", previous["revision"]
        endpoint = "statements" if view == "income" else view
        params = dict(prime=prime, year=store.YEAR)
        if expense_revision:
            params.update(
                accounting="true",
                review="true",
                include_expenses="true",
                expense_revision=expense_revision,
            )
        if (prime, view) == ("spark", "cash-flow"):
            params["review"] = "true"
        response = await client.get(f"/v3/reporting/{endpoint}", params=params)
        response.raise_for_status()
        report = response.json()
        if expense_revision and report["shared_expense_input"]["revision_id"] != expense_revision:
            raise ValueError("Selected Spark expenses differ")
        report = statement_layout.apply(view, prime, report)
        if (prime, view) == ("spark", "cash-flow"):
            latest = store.read(conn, prime, store.YEAR, "income")
            if latest:
                income = store.read(conn, prime, store.YEAR, "income", latest["revision"])
                statement_layout.match_savings_coverage(report, json.loads(gzip.decompress(income["body_gzip"]))["report"])
        revision, body = store.project(report, prime, store.YEAR, view, as_of)
        if store.fingerprint(conn, prime, view, as_of, code, expense_revision) != expected:
            return "inputs_advanced", None
        store.publish(conn, prime, store.YEAR, view, as_of, revision, body, expected)
        return "published", revision
    finally:
        conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,))


async def run(args):
    code = os.environ.get("RAILWAY_GIT_COMMIT_SHA")
    if not code and shutil.which("git"):
        git = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
        code = git.stdout.strip()
    code = code or store.PROJECTION_VERSION
    app = create_app(candidate_reader=True)
    failed = False
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://reporting"
        ) as client:
            with connect(autocommit=True) as conn:
                conn.execute(store.DDL)
                while True:
                    as_of = min(
                        datetime.now(UTC).date() - timedelta(days=1), date(store.YEAR, 12, 31)
                    )
                    failed = await sweep(conn, client, args, as_of, code)
                    if not args.watch:
                        break
                    await asyncio.sleep(45)
    return int(failed)


async def sweep(conn, client, args, as_of, code):
    failed = False
    for prime in args.prime or ("spark", *[p for p in PRIMES if p != "spark"]):
        for view in args.view or store.VIEWS:
            try:
                status, revision = await refresh(conn, client, prime, view, as_of, code, args.force)
                if not args.watch or status != "unchanged":
                    print(
                        json.dumps(dict(prime=prime, view=view, status=status, revision=revision)),
                        flush=True,
                    )
            except Exception as exc:
                failed = True
                error = dict(prime=prime, view=view, status="failed", error_type=type(exc).__name__)
                if isinstance(exc, httpx.HTTPStatusError):
                    error["http_status"] = exc.response.status_code
                print(json.dumps(error), flush=True)
                if conn.closed or conn.broken:
                    raise
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prime", action="append", choices=PRIMES)
    parser.add_argument("--view", action="append", choices=store.VIEWS)
    parser.add_argument("--env-file")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if args.watch and args.force:
        parser.error("--force applies to single runs")
    load_dotenv(args.env_file)
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
