"""Collect closing stocks at month ends and latest completed UTC day; no daily P&L."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

from dotenv import load_dotenv

from ..store.db import connect
from .balance_sheet_sources import collect
from .balance_sheet_store import DDL, publish, year_rows
from .spark_reporting_job import month_dates
from .verification import digest


def refresh(conn, cutoff, code, progress=None):
    from .spark_opening_equity import POLICY

    row = conn.execute(
        "SELECT document->'closing_pins' FROM reporting_spark_components WHERE cutoff=%s ORDER BY publication_order DESC LIMIT 1",
        (cutoff,),
    ).fetchone()
    document = collect(
        cutoff, candidates=row[0] if row else {}, progress=progress, include_entity_controls=True
    )
    if document.get("opening_equity") != POLICY:
        raise ValueError("Spark balance publication requires the approved opening-equity policy")
    revision = publish(conn, document, code)
    return revision, document


def replay_closing_evidence(conn, cutoff, code, field):
    """Add independently verifiable evidence to a retained closing document."""
    from .balance_sheet_accounting import collect_arkis
    from .balance_sheet_sources import rpc

    row = next(
        (r for r in year_rows(conn, cutoff.year, as_of=cutoff) if r["cutoff"] == cutoff.isoformat()),
        None,
    )
    if row is None:
        raise ValueError(f"No retained Spark closing stocks at {cutoff}")
    document = row["document"]
    accounting = document.get("accounting", {})
    if field == "subproxy_fee_stocks":
        from .balance_sheet_sources import Reader
        from .spark_subproxy_fee_stocks import collect as collect_subproxy_fees

        if field in document and all(value is not None for value in document[field].values()):
            return row["revision_id"], document
        reader = Reader(document["pins"])
        evidence = collect_subproxy_fees(reader)
        if all(value is None for value in evidence.values()):
            raise ValueError(f"SubProxy fee stocks unavailable at {cutoff}")
        document = {**document, field: evidence, "reads": [*document["reads"], *reader.reads]}
        document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
        return publish(conn, document, code), document
    if field == "msc_ledger":
        from .msc_gross_ledger import collect as collect_msc

        if document.get(field, {}).get("result", {}).get("status") == "available":
            return row["revision_id"], document
        ledger = collect_msc(cutoff, rpc)
        if ledger["result"]["status"] != "available":
            raise ValueError(f"Gross settlement obligations unavailable at {cutoff}")
        document = {**document, field: ledger}
        document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
        return publish(conn, document, code), document
    if field == "sky_direct_debt_replayed":
        from ..domain.config import load_prime_by_id
        from .balance_sheet_accounting import PSMS, collect_psm_ownership
        from .balance_sheet_sources import Reader

        if document.get(field) or all(
            accounting.get("sde", {}).get(key, {}).get("status") == "available" for key in PSMS
        ):
            return row["revision_id"], document
        reader = Reader(document["pins"])
        evidence = collect_psm_ownership(reader, load_prime_by_id("spark"), document, cutoff)
        if set(evidence) != set(PSMS) or any(row["status"] != "available" for row in evidence.values()):
            raise ValueError(f"PSM ownership evidence unavailable at {cutoff}")
        document = {
            **document, field: True, "psm_ownership": evidence,
            "reads": [*document["reads"], *reader.reads],
        }
        document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
        return publish(conn, document, code), document
    if field == "genesis_capital":
        from .spark_genesis_capital import GRANT_BLOCK, collect as collect_genesis

        block = document["pins"]["ethereum"]["block"]
        prior = document.get(field, accounting.get("genesis_capital", {}))
        if prior.get("status") == "available" and (
            block < GRANT_BLOCK or prior.get("includes_grant")
        ):
            return row["revision_id"], document
        proof = collect_genesis(block, rpc)
        if proof["status"] != "available":
            raise ValueError(f"Genesis capital receipt evidence unavailable at {cutoff}")
        document = {**document, field: proof}
        document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
        return publish(conn, document, code), document
    if field == "opening_equity":
        # A restated opening (accounting-reference 505f039) applies to every 2026
        # month; the closing stocks themselves do not change.
        from .spark_opening_equity import POLICY
        from .spark_payables import POLICY as payables_policy

        if document.get(field) == POLICY and document.get("operating_payables") == payables_policy:
            return row["revision_id"], document
        document = {**document, field: POLICY, "operating_payables": payables_policy}
        document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
        return publish(conn, document, code), document
    if field != "arkis_investment":
        raise ValueError(f"Unknown closing evidence replay: {field}")
    prior = accounting.get("investments", {}).get("arkis_safe", {})
    if prior.get("status") == "available" or field in document:
        return row["revision_id"], document
    evidence = collect_arkis(document["pins"]["ethereum"]["block"], rpc)
    if evidence["status"] != "available":
        raise ValueError(f"{field} receipt evidence unavailable at {cutoff}")
    document = {**document, field: evidence}
    document["proof_hash"] = digest({k: v for k, v in document.items() if k != "proof_hash"})
    return publish(conn, document, code), document


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2026, 1, 1))
    parser.add_argument(
        "--to",
        dest="end",
        type=date.fromisoformat,
        default=datetime.now(UTC).date() - timedelta(days=1),
    )
    parser.add_argument("--output-dir")
    replay = parser.add_mutually_exclusive_group()
    replay.add_argument("--replay-arkis", action="store_true", help="Replay only the equity investment")
    replay.add_argument("--replay-sky-direct-debt", action="store_true", help="Replay net Sky debt from retained ownership")
    replay.add_argument("--replay-gross-msc", action="store_true", help="Replay gross settlement receivables and payables")
    replay.add_argument("--replay-subproxy-fee-stocks", action="store_true", help="Replay SubProxy stable fee token holdings")
    replay.add_argument("--replay-genesis", action="store_true", help="Replay only proven genesis capital")
    replay.add_argument("--replay-opening-equity", action="store_true", help="Carry the current opening equity and payables policies")
    parser.add_argument("--workers", type=int, choices=[1, 2, 3], default=1)
    args = parser.parse_args()
    if (
        not date(2026, 1, 1) <= args.start <= args.end < datetime.now(UTC).date()
        or args.end.year != 2026
    ):
        parser.error("Completed Spark 2026 dates required")
    import subprocess

    code = (
        os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    )
    with connect(autocommit=True) as conn:
        if not conn.execute(
            "SELECT pg_try_advisory_lock(hashtext('spark-closing-stocks-v1'))"
        ).fetchone()[0]:
            raise SystemExit("Closing publisher already running")
        conn.execute(DDL)

        def run(cutoff):
            with connect(autocommit=True) as worker_conn:
                return process(worker_conn, cutoff)

        def process(worker_conn, cutoff):
            if args.replay_arkis or args.replay_sky_direct_debt or args.replay_gross_msc or args.replay_subproxy_fee_stocks or args.replay_genesis or args.replay_opening_equity:
                field = (
                    "opening_equity" if args.replay_opening_equity
                    else "arkis_investment" if args.replay_arkis
                    else "sky_direct_debt_replayed" if args.replay_sky_direct_debt
                    else "msc_ledger" if args.replay_gross_msc
                    else "genesis_capital" if args.replay_genesis
                    else "subproxy_fee_stocks"
                )
                revision, doc = replay_closing_evidence(worker_conn, cutoff, code, field)
            else:
                revision, doc = refresh(
                    worker_conn,
                    cutoff,
                    code,
                    progress=lambda item, cutoff=cutoff: print(
                        json.dumps({"cutoff": str(cutoff), "stage": item}), flush=True
                    ),
                )
            if args.output_dir:
                import gzip
                from pathlib import Path

                p = Path(args.output_dir)
                p.mkdir(exist_ok=True, parents=True)
                with gzip.open(p / (str(cutoff) + ".json.gz"), "wt") as f:
                    json.dump(doc, f)
            print(
                json.dumps(
                    {
                        "cutoff": str(cutoff),
                        "revision": revision,
                        "status": "partial" if doc["errors"] else "succeeded",
                        "errors": doc["errors"],
                    }
                ),
                flush=True,
            )

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(run, reversed(month_dates(args.start, args.end))))


if __name__ == "__main__":
    main()
