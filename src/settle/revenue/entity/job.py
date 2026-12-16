"""Publish one prime's event-backed month ends and current MTD, independently of MSC.

python -m settle.revenue.entity.job --prime grove --from 2026-01-01 --to 2026-12-04
"""

import argparse
import gzip
import json
import os
import re
import subprocess
import sys
import traceback
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path

from dotenv import load_dotenv
from psycopg.rows import dict_row

from ...extract.input_cache import InputCacheError, revenue_input_scope
from ...store.db import connect
from .. import financial_store
from ..cash_flow import collector
from ..cash_flow.job import month_dates
from ..cash_flow.store import DDL as CAPTURE_DDL
from ..financial import statements
from ..verification import canonical
from . import store
from .build import build
from .config import SUPPORTED, capture_config, expenses, load
from .project import known


def income_source(conn, prime, cutoff):
    rows = financial_store.year_rows(conn, prime, cutoff.year, include_rwa=prime == "grove")
    return statements(
        prime,
        cutoff.year,
        cutoff,
        rows,
        monthly=True,
        rollups=True,
        rwa=True,
        allocation_rewards=True,
        offchain=True,
        archive=True,
    )


def debt(config, evidence):
    if config.get("debt_measurement"):
        from .measured_debt import collect as measured_debt

        try:
            return measured_debt(config, evidence)
        except Exception as exc:
            return known(
                reason="Pinned reporting debt unavailable: " + type(exc).__name__,
                recognition="closing_balance",
            )
    import yaml

    path = Path(__file__).resolve().parents[4] / "config" / (config["prime"] + ".yaml")
    cfg = yaml.safe_load(path.read_text())
    ilks = [cfg.get("ilk_bytes32"), *cfg.get("extra_ilks", [])]
    ilks = [i for i in ilks if i]
    if not ilks:
        return known("0", recognition="closing_balance", refs=["configuration:no_allocator_ilk"])
    pin = evidence["chains"].get("ethereum", {}).get("pins", {}).get("closing", {})
    if not pin:
        return known(reason="Ethereum closing pin missing", recognition="closing_balance")
    try:
        from ...extract._keccak import keccak256

        selector = keccak256(b"ilks(bytes32)")[:4].hex()
        values = []
        reads = []
        for ilk in ilks:
            raw = collector.rpc(
                "ethereum",
                "eth_call",
                [
                    {
                        "to": "0x35d1b3f3d7966a1dfe207aa4514c12a259a0492b",
                        "data": "0x" + selector + ilk[2:],
                    },
                    hex(pin["block"]),
                ],
            )
            if len(raw) != 2 + 64 * 5:
                raise ValueError("Malformed Vat.ilks")
            words = [int(raw[2 + i : 2 + i + 64], 16) for i in range(0, 320, 64)]
            with localcontext() as ctx:
                ctx.prec = 100
                values.append(Decimal(words[0]) * Decimal(words[1]) / Decimal(10**45))
            reads.append(dict(ilk=ilk, block=pin["block"], result=raw))
        result = known(
            sum(values, Decimal(0)), recognition="closing_balance", refs=["Vat.ilks(Art*rate)"]
        )
        result["evidence"] = reads
        return result
    except Exception as exc:
        return known(
            reason="Pinned gross Sky debt unavailable: " + type(exc).__name__,
            recognition="closing_balance",
        )


def refresh(
    conn,
    prime,
    cutoff,
    code,
    cache_dir,
    progress=None,
    evidence=None,
    dry_run=False,
    native_months=None,
):
    config = load(prime)
    capture = capture_config(config)
    if evidence is None:
        evidence = collector.collect(cutoff, config=capture, cache_dir=cache_dir, progress=progress)
    from .cash_valuations import enrich as value_cash_equivalents

    evidence = value_cash_equivalents(evidence, config)
    from ..cash_flow.accuracy import collect as allocation_history

    evidence["accuracy"] = allocation_history(evidence, capture, cache_dir, progress)
    from .maple_cash import collect as maple_queue_payments

    if queue_evidence := maple_queue_payments(evidence, config):
        evidence["maple_queue"] = queue_evidence
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT revision_id,result,result_hash FROM revenue_results WHERE prime=%s AND cutoff=%s ORDER BY publication_order DESC LIMIT 1",
            (prime, cutoff),
        )
        raw = cur.fetchone()
    from ..verification import digest

    if raw and digest(raw["result"]) != raw["result_hash"]:
        raise ValueError("Retained closing source hash differs")
    result = canonical(raw["result"]) | {"_revision_id": raw["revision_id"]} if raw else None
    from .indexed_lending_cash import collect as lending_withdrawals

    if withdrawals := lending_withdrawals(evidence, config):
        evidence["indexed_lending_cash"] = withdrawals
    from .native_positions import collect as native_positions

    # Native monthly facts feed both current income and cumulative retained
    # earnings. A shared replay dict avoids recollecting prior months per cutoff.
    native_months = native_months if native_months is not None else {}
    if prime == "skybase":
        from .direct_dr import collect as direct_dr

        try:
            catchup = direct_dr()
        except Exception as exc:
            catchup = None
            if progress:
                progress("ethereum", "direct-dr-unavailable:" + type(exc).__name__)
        from .dr_correction import collect as dr_correction

        try:
            correction = dr_correction()
        except Exception as exc:
            correction = None
            if progress:
                progress("ethereum", "dr-correction-unavailable:" + type(exc).__name__)
        for end in month_dates(date(2026, 1, 1), cutoff):
            key = str(end)[:7]
            if key not in native_months or native_months[key]["cutoff"] != str(end):
                native_months[key] = dict(
                    prime=prime,
                    cutoff=str(end),
                    positions={},
                    configuration_revision=config["revision"],
                    direct_dr=catchup,
                    dr_correction=correction,
                )
            if "treasury" not in native_months[key]:
                from .skybase_treasury import collect as treasury

                try:
                    past = (
                        evidence
                        if end == cutoff
                        else collector.collect(
                            end, config=capture, cache_dir=cache_dir, progress=progress
                        )
                    )
                    native_months[key]["treasury"] = treasury(
                        end, value_cash_equivalents(past, config), config
                    )
                except Exception as exc:
                    native_months[key]["treasury"] = {
                        "gains": known(
                            reason="Native treasury evidence unavailable: " + type(exc).__name__
                        )
                    }
        from .native_ledger import cash_facts

        for end in month_dates(date(2026, 1, 1), cutoff):
            key = str(end)[:7]
            if "cash_ledger" not in native_months[key]:
                past = (
                    evidence
                    if end == cutoff
                    else value_cash_equivalents(
                        collector.collect(
                            end, config=capture, cache_dir=cache_dir, progress=progress
                        ),
                        config,
                    )
                )
                payments = json.loads(
                    Path(__file__).with_name(prime + "-payments.json").read_text()
                )
                native_months[key]["cash_ledger"] = cash_facts(
                    config, past, native_months[key], payments
                )
    if prime == "keel":
        from .keel_ledger import opening as opening_equity
        from .native_ledger import cash_facts

        for end in month_dates(date(2026, 1, 1), cutoff):
            key = str(end)[:7]
            fact = native_months.setdefault(
                key,
                dict(
                    prime=prime,
                    cutoff=str(end),
                    positions={},
                    configuration_revision=config["revision"],
                ),
            )
            if "cash_ledger" not in fact:
                past = (
                    evidence
                    if end == cutoff
                    else value_cash_equivalents(
                        collector.collect(
                            end, config=capture, cache_dir=cache_dir, progress=progress
                        ),
                        config,
                    )
                )
                payments = json.loads(
                    Path(__file__).with_name(prime + "-payments.json").read_text()
                )
                fact["cash_ledger"] = cash_facts(config, past, fact, payments)
                if str(end) == config["opening_cutoff"]:
                    fact["opening_equity"] = opening_equity(config, past, debt(config, past))
    if config.get("business_model") != "demand_only":
        for end in month_dates(date(2026, 1, 1), cutoff):
            key = str(end)[:7]
            if key not in native_months or native_months[key]["cutoff"] != str(end):
                native_months[key] = native_positions(
                    config, end, evidence if end == cutoff else {"chains": {}}, progress
                )
    if prime == "grove":
        from .chronicle import collect as chronicle

        chronicle_fact = next(
            (v["chronicle"] for v in native_months.values() if "chronicle" in v), None
        )
        if chronicle_fact is None:
            try:
                chronicle_fact = chronicle()
            except Exception as exc:
                chronicle_fact = dict(status="unavailable", error_type=type(exc).__name__)
        for value in native_months.values():
            value["chronicle"] = chronicle_fact
    prior_balance = None
    if prime == "grove":
        from .grove_balance import collect as grove_balance
        from .grove_balance import prior as grove_prior

        current = native_months[str(cutoff)[:7]]
        if current.get("grove_balance", {}).get("cutoff") != str(cutoff):
            current["grove_balance"] = grove_balance(config, cutoff, evidence)
        prior_balance = grove_prior(conn, cutoff)
    facts = native_months.get(str(cutoff)[:7], {}).get("positions", {})
    stocks = {key: value["closing"] for key, value in facts.items()}
    sky_direct_assets = None
    if config.get("net_sky_direct_closing_stocks"):
        from .ownership import closing as closing_ownership

        stocks, sky_direct_assets = closing_ownership(
            config, native_months[str(cutoff)[:7]], cutoff
        )
    income = income_source(conn, prime, cutoff)
    from .capital import collect as capital_receipts
    from .transaction_scan import collect as discover_transactions

    scan = discover_transactions(config, cutoff, progress=progress)
    if prime == "grove":
        from .grove_sky_cash import collect as collect_sky_cash
        from .grove_venue_cash import match_agora

        evidence["grove_sky_cash"] = collect_sky_cash(evidence, config)
        evidence["grove_agora_cash"] = match_agora(scan)

    document = build(
        cutoff,
        config,
        income,
        result,
        evidence,
        expenses(prime),
        debt(config, evidence),
        stocks=stocks,
        capital=capital_receipts(config, cutoff),
        income_sources=monthly_income_sources(conn, prime, cutoff),
        native_months=native_months,
        sky_direct_assets=sky_direct_assets,
        prior_balance=prior_balance,
    )
    document["transaction_scan"] = scan
    document["coverage"]["transaction_discovery"] = document["transaction_scan"]["summary"]
    revision = None if dry_run else store.publish(conn, document, code)
    return revision, document


@revenue_input_scope
def finalized_refresh(*args, as_of, **kwargs):
    """Use the shared finalized input cache for all invoking-thread reads too."""
    return refresh(*args, **kwargs)


def monthly_income_sources(conn, prime, cutoff):
    """At most 12 immutable MTD results; never substitute a stale month-end."""
    if prime != "osero":
        return {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT DISTINCT ON(date_trunc('month',cutoff)) cutoff,revision_id,result,result_hash
          FROM revenue_results WHERE prime=%s AND cutoff BETWEEN %s AND %s
          AND (cutoff=(date_trunc('month',cutoff)+interval '1 month - 1 day')::date OR cutoff=%s)
          ORDER BY date_trunc('month',cutoff),cutoff DESC,publication_order DESC""",
            (prime, date(2026, 1, 1), cutoff, cutoff),
        )
        rows = cur.fetchall()
    from ..verification import digest

    result = {}
    for r in rows:
        if digest(r["result"]) != r["result_hash"]:
            raise ValueError("Osero retained income source changed")
        result[str(r["cutoff"])[:7]] = canonical(r["result"]) | {"_revision_id": r["revision_id"]}
    return result


_URL = re.compile(r"(?:https?|wss?|postgres(?:ql)?)://\S+")


def redact(text):
    """Error text without endpoints: RPC and database URLs carry credentials."""
    return _URL.sub("<url>", text)


def failure_status(exc, cutoff, latest):
    """A day whose closing block is not yet final is retried, not failed.

    Shortly after 00:00 UTC the newest cutoff's closing block can still be
    inside HyperSync's reorg margin (500 Ethereum blocks, ~100 minutes), so its
    inputs cannot be certified yet. Later runs pick it up. The same error on an
    older cutoff is a real coverage failure.
    """
    return "deferred" if isinstance(exc, InputCacheError) and cutoff == latest else "failed"


def latest_eligible_cutoff(today=None):
    return min((today or datetime.now(UTC).date()) - timedelta(days=1), date(2026, 12, 31))


def _main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prime", required=True, choices=SUPPORTED)
    p.add_argument("--from", dest="start", type=date.fromisoformat)
    p.add_argument(
        "--to",
        dest="end",
        type=date.fromisoformat,
        default=latest_eligible_cutoff(),
    )
    p.add_argument("--env-file")
    p.add_argument("--output-dir")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--cache-dir", default="/tmp/settle-entity-reporting")
    a = p.parse_args()
    if a.output_dir:
        output = Path(a.output_dir)
        if output.exists() and any(output.iterdir()):
            p.error(
                "Use an empty output directory for each replay; old files must not mask failed months"
            )
        output.mkdir(parents=True, exist_ok=True)
    load_dotenv(a.env_file)
    # This job already requires a database for its retained source selections.
    # Its primitive reads must use that database too, not local-only caches.
    os.environ.setdefault("SETTLE_REQUIRE_POSTGRES", "1")
    import signal

    signal.alarm(int(os.environ.get("ENTITY_JOB_TIMEOUT_SECONDS", "21600")))
    start = a.start or date(2026, 1, 1)
    if not date(2026, 1, 1) <= start <= a.end < datetime.now(UTC).date() or a.end.year != 2026:
        p.error("Completed 2026 UTC dates are required")
    code = (
        os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    )
    failed = False
    with connect(autocommit=True) as conn:
        if not a.dry_run:
            conn.execute(store.DDL)
            conn.execute(CAPTURE_DDL)
        else:
            os.environ["CASH_FLOW_CAPTURE_PERSIST"] = "0"
        if not conn.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))",
            (("entity-reporting-preview:" if a.dry_run else "entity-reporting:") + a.prime,),
        ).fetchone()[0]:
            print(json.dumps(dict(prime=a.prime, status="already_running")), flush=True)
            return
        native_months = {}
        for cutoff in month_dates(start, a.end):
            try:
                if not a.dry_run:
                    conn.execute(
                        """INSERT INTO reporting_entity_attempts(prime,cutoff,status) VALUES(%s,%s,'running')
                        ON CONFLICT(prime,cutoff) DO UPDATE SET status='running',attempted_at=now(),error_type=NULL""",
                        (a.prime, cutoff),
                    )
                revision, doc = finalized_refresh(
                    conn,
                    a.prime,
                    cutoff,
                    code,
                    a.cache_dir,
                    as_of=cutoff,
                    dry_run=a.dry_run,
                    native_months=native_months,
                    progress=lambda chain, stage, cutoff=cutoff: print(
                        json.dumps(
                            dict(prime=a.prime, cutoff=str(cutoff), chain=chain, stage=stage)
                        ),
                        flush=True,
                    ),
                )
                if a.output_dir:
                    root = Path(a.output_dir)
                    root.mkdir(parents=True, exist_ok=True)
                    with gzip.open(root / (str(cutoff) + ".json.gz"), "wt") as f:
                        json.dump(doc, f)
                print(
                    json.dumps(
                        dict(
                            prime=a.prime,
                            cutoff=str(cutoff),
                            revision=revision,
                            event_count=len(doc["events"]),
                            missing_chains=doc["coverage"]["missing_chains"],
                            unclassified_events=doc["coverage"]["unclassified_events"],
                        )
                    ),
                    flush=True,
                )
                if not a.dry_run:
                    conn.execute(
                        "UPDATE reporting_entity_attempts SET status=%s,revision_id=%s WHERE prime=%s AND cutoff=%s",
                        (
                            "partial"
                            if doc["coverage"]["missing_chains"]
                            or doc["coverage"]["unclassified_events"]
                            else "succeeded",
                            revision,
                            a.prime,
                            cutoff,
                        ),
                    )
            except Exception as exc:
                status = failure_status(exc, cutoff, a.end)
                failed = failed or status == "failed"
                if not a.dry_run:
                    conn.execute(
                        "UPDATE reporting_entity_attempts SET status=%s,error_type=%s WHERE prime=%s AND cutoff=%s",
                        (status, type(exc).__name__, a.prime, cutoff),
                    )
                print(
                    json.dumps(
                        dict(
                            prime=a.prime,
                            cutoff=str(cutoff),
                            status=status,
                            error_type=type(exc).__name__,
                            error=redact(str(exc))[:500],
                        )
                    ),
                    flush=True,
                )
                if status == "failed":
                    print(redact(traceback.format_exc()), file=sys.stderr, flush=True)
        if failed:
            raise SystemExit(1)


def main():
    previous = os.environ.get("SETTLE_REQUIRE_POSTGRES")
    try:
        return _main()
    finally:
        if previous is None:
            os.environ.pop("SETTLE_REQUIRE_POSTGRES", None)
        else:
            os.environ["SETTLE_REQUIRE_POSTGRES"] = previous


if __name__ == "__main__":
    main()
