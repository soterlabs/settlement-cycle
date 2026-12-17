"""Publish event-backed cash-flow months. Read-only chain collection, no MSC replay."""

import argparse
import calendar
import gzip
import json
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

from ...store.db import connect
from . import accuracy, collector, store
from .build import build, income_report
from .config import load


def month_dates(start, end):
    cursor = start.replace(day=1)
    result = []
    while cursor <= end:
        last = cursor.replace(day=calendar.monthrange(cursor.year, cursor.month)[1])
        if start <= last <= end:
            result.append(last)
        cursor = last + timedelta(days=1)
    if end not in result:
        result.append(end)
    return sorted(result, reverse=True)


def pending_issuer_replays(conn, end, policy):
    """Refresh old cash bridges after later payments finalize old income."""
    from psycopg.errors import UndefinedTable
    try:
        components = conn.execute("""SELECT DISTINCT ON(cutoff) cutoff,revision_id,document->'issuer_income'
            FROM reporting_spark_components WHERE cutoff BETWEEN %s AND %s
            AND cutoff=(date_trunc('month',cutoff)+interval '1 month - 1 day')::date
            ORDER BY cutoff,publication_order DESC""", (date(end.year,1,1),end)).fetchall()
    except UndefinedTable:
        return set()
    cash = conn.execute("""SELECT DISTINCT ON(cutoff) cutoff,document->'dependencies'->>'issuer_period_revision'
        FROM reporting_cash_flow_publications WHERE prime='spark' AND policy_version=%s
        AND cutoff BETWEEN %s AND %s ORDER BY cutoff,publication_order DESC""",
        (policy,date(end.year,1,1),end)).fetchall()
    previous = dict(cash)
    return {cutoff for cutoff,revision,programs in components
            if previous.get(cutoff) != revision and any(
                p.get("basis") == "issuer_observed_payment_period_daily_accrual.v1"
                for p in (programs or {}).values())}


def pending_expense_replays(conn, end, policy):
    """Refresh historical reviewed cash bridges when dated expense inputs change."""
    from ..reporting_expenses import snapshot

    expense = snapshot("spark", end.year)
    sources = expense["snapshot"]["source"]
    months = {
        month for name in ("user_campaigns", "stablecoin_incentives", "november_2026", "anchorage_expense")
        for month in sources.get(name, {}).get("months", ())
    }
    cutoffs = []
    for month in sorted(months):
        year, number = map(int, month.split("-"))
        cutoff = date(year, number, calendar.monthrange(year, number)[1])
        if cutoff <= end:
            cutoffs.append(cutoff)
    if not cutoffs:
        return set()
    rows = conn.execute(
        """SELECT DISTINCT ON(cutoff) cutoff, document->'dependencies'->>'expense_revision'
           FROM reporting_cash_flow_publications
           WHERE prime='spark' AND policy_version=%s AND cutoff=ANY(%s)
           ORDER BY cutoff,publication_order DESC""",
        (policy, cutoffs),
    ).fetchall()
    previous = dict(rows)
    return {cutoff for cutoff in cutoffs if previous.get(cutoff) != expense["revision_id"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", type=date.fromisoformat)
    parser.add_argument(
        "--to",
        dest="end",
        type=date.fromisoformat,
        default=datetime.now(UTC).date() - timedelta(days=1),
    )
    parser.add_argument("--env-file")
    parser.add_argument(
        "--cache-dir", default=os.environ.get("CASH_FLOW_CACHE_DIR", "/tmp/settle-cash-flow")
    )
    parser.add_argument(
        "--evidence-dir", help="Reuse independently collected public evidence files"
    )
    parser.add_argument("--output-dir", help="Write a reviewable public-data preview")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--replay-arbitrum-balances", action="store_true",
                        help="Recover missing Arbitrum reads and identical retained boundary balances")
    parser.add_argument("--review", action="store_true", default=None, help="Use reviewed Spark accounting, expanded Safes and authenticated SDE principal")
    parser.add_argument("--replay-xlayer", action="store_true",
                        help="Backfill the complete X Layer savings cash history on retained statements")
    args = parser.parse_args()
    if args.replay_xlayer and args.replay_arbitrum_balances:
        parser.error("Choose one scoped cash replay")
    load_dotenv(args.env_file)
    if args.review is None:
        args.review = os.environ.get("SPARK_REPORTING_REVIEW_ENABLED") == "1"
    config = load(review=args.review)
    if args.dry_run:
        os.environ["CASH_FLOW_CAPTURE_PERSIST"] = "0"
    start = args.start or args.end.replace(day=1) - timedelta(days=1)
    if (
        start.year != 2026
        or args.end.year != 2026
        or not start <= args.end < datetime.now(UTC).date()
    ):
        parser.error("Spark 2026 completed UTC days are required")
    code = (
        os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    )
    with connect(autocommit=True) as conn:
        if not args.dry_run:
            store.apply_schema(conn)
            if not conn.execute(
                "SELECT pg_try_advisory_lock(hashtext('reporting-cash-flow-spark-v1'))"
            ).fetchone()[0]:
                raise SystemExit("Another cash-flow publisher is running")
        failed = False
        dates = set(month_dates(start, args.end))
        if args.review and args.start is None:
            dates |= pending_issuer_replays(conn, args.end, config["policy"])
            dates |= pending_expense_replays(conn, args.end, config["policy"])
        from .balance_replay import replay_balances, verified_balance_index

        recovered_balances = {}
        perimeter_cache = {}
        retained_balances = (
            verified_balance_index(store.year_rows(conn, "spark", 2026, as_of=args.end), config["revision"])
            if args.replay_arbitrum_balances else {}
        )
        for cutoff in sorted(dates, reverse=True):
            try:
                if args.replay_arbitrum_balances or args.replay_xlayer:
                    retained = next(
                        (row for row in store.year_rows(conn, "spark", 2026, as_of=cutoff)
                         if row["cutoff"] == cutoff.isoformat()
                         and row["policy_version"] == config["policy"]),
                        None,
                    )
                    if retained is None:
                        raise ValueError(f"No retained cash flow for {cutoff}")
                    document = retained["document"]
                    events = conn.execute(
                        "SELECT evidence FROM reporting_cash_flow_publications WHERE revision_id=%s",
                        (retained["revision_id"],),
                    ).fetchone()[0]
                    if args.replay_xlayer:
                        from .xlayer_replay import replay as replay_xlayer

                        source = collector.collect_chain(
                            "xlayer", cutoff, config,
                            args.cache_dir or os.environ.get("CASH_FLOW_CACHE_DIR", "/tmp/settle-cash-flow"),
                        )
                        document, events = replay_xlayer(document, events, source, config)
                    else:
                        document = replay_balances(
                            document, config, cache=recovered_balances, retained=retained_balances
                        )
                else:
                    path = Path(args.evidence_dir) / f"{cutoff}.json.gz" if args.evidence_dir else None
                    if path and path.exists():
                        with gzip.open(path, "rt") as f:
                            evidence = json.load(f)
                        if evidence["cutoff"] != str(cutoff):
                            raise ValueError("Evidence cutoff differs")
                    else:
                        evidence = collector.collect(
                            cutoff,
                            cache_dir=args.cache_dir, config=config,
                            progress=lambda ch, n, cutoff=cutoff: print(
                                json.dumps({"cutoff": str(cutoff), "chain": ch, "stage": n}), flush=True
                            ),
                        )
                    evidence["accuracy"] = accuracy.collect(
                        evidence,
                        config,
                        args.cache_dir,
                        progress=lambda ch, n, cutoff=cutoff: print(
                            json.dumps({"cutoff": str(cutoff), "accuracy_chain": ch, "events": n}),
                            flush=True,
                        ),
                    )
                    income = income_report(conn, cutoff, review=args.review)
                    if args.review:
                        from .sde import complete as complete_sde
                        income = complete_sde(conn, cutoff, income)
                    document, events = build(evidence, income, config=config)
                if args.review and not (args.replay_arbitrum_balances or args.replay_xlayer):
                    from . import cash_perimeter

                    proof = cash_perimeter.collect(document, config, cache=perimeter_cache)
                    document = cash_perimeter.apply(document, config, proof)
                revision = None if args.dry_run else store.publish(conn, document, events, code)
                if args.output_dir:
                    out = Path(args.output_dir)
                    out.mkdir(parents=True, exist_ok=True)
                    with gzip.open(out / f"{cutoff}.json.gz", "wt") as f:
                        json.dump(
                            {"document": document, "events": events, "revision_id": revision}, f
                        )
                print(
                    json.dumps(
                        {
                            "cutoff": str(cutoff),
                            "revision": revision,
                            "event_count": len(events),
                            "missing_chains": document["coverage"]["missing_chains"],
                            "unclassified_events": document["coverage"]["unclassified_events"],
                        }
                    ),
                    flush=True,
                )
            except Exception as exc:
                print(
                    json.dumps(
                        {
                            "cutoff": str(cutoff),
                            "status": "failed",
                            "error_type": type(exc).__name__,
                        }
                    ),
                    flush=True,
                )
                failed = True
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
