"""Publish independent monthly Spark reporting inputs, with a daily MTD refresh."""

import argparse
import calendar
import json
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import localcontext

from ..domain.config import load_prime_by_id
from ..domain.period import Month, Period
from ..domain.primes import Chain
from ..extract.hypersync_store import _reorg_margin
from ..store.db import connect
from . import spark_reporting_store, store
from .spark_onchain import (
    WETH,
    Source,
    certified_boundary,
    certified_saved_boundary,
    collect,
    gains,
)


def month_dates(start, end):
    dates = set()
    cursor = start.replace(day=1)
    while cursor <= end:
        closing = cursor.replace(day=calendar.monthrange(cursor.year, cursor.month)[1])
        if start <= closing <= end:
            dates.add(closing)
        cursor = closing + timedelta(days=1)
    dates.add(end)
    return sorted(dates)


def calculate(cutoff, *, daily_pins=None, native_venues=None, review_inputs=False):
    prime = load_prime_by_id("spark")
    first = cutoff.replace(day=1)
    chains = [*WETH, "avalanche_c", "robinhood"]

    def pins(day):
        def block(chain):
            candidate = (daily_pins or {}).get(str(day), {}).get(chain)
            return Chain(chain), (
                certified_saved_boundary(chain, day, candidate)
                if candidate is not None
                else certified_boundary(chain, day, _reorg_margin())
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            return dict(pool.map(block, chains))

    opening, closing = pins(first - timedelta(days=1)), pins(cutoff)
    period = Period.from_month(Month(cutoff.year, cutoff.month), closing, as_of=cutoff)
    source = Source(prime, period, opening, daily_pins=daily_pins)
    source.review_scope = review_inputs
    document = collect(
        prime,
        period,
        opening,
        source=source,
        native_venues=native_venues,
        progress=lambda component: print(
            json.dumps({"cutoff": str(cutoff), "stage": component}), flush=True
        ),
    )
    document.update(
        opening_pins={str(k): v for k, v in opening.items()},
        closing_pins={str(k): v for k, v in closing.items()},
    )
    if review_inputs:
        add_review_inputs(document, source)
    return document


def add_review_inputs(document, source):
    """Worker-only economic attribution; failures remain explicitly incomplete."""
    from .spark_onchain import CURATORS, curator_fees
    from .cash_flow.config import load as cash_config
    from .spark_sde_cash import collect as sde_cash
    from .spark_sky_staking import collect as sky_staking
    from .spark_steakhouse import collect as steakhouse

    try:
        document["sky_staking"] = sky_staking(source)
    except Exception as exc:
        document["sky_staking"] = {"status": "unavailable", "error": type(exc).__name__}

    try:
        document["steakhouse"] = steakhouse(source)
    except Exception as exc:
        document["steakhouse"] = {"status": "unavailable", "error": type(exc).__name__}

    from .spark_launch_liquidity import monthly as launch_month
    document["launch_liquidity"] = launch_month(document["cutoff"], include_reviewed_returns=True)
    from .msc_gross_ledger import funding_correction

    correction = funding_correction(document["cutoff"])
    if correction:
        document["sky_funding_reconciliation_iv"] = correction
    from .spark_anchorage_receipt_interest import monthly as anchorage_month

    from .spark_maple_direct import monthly as maple_month
    from .spark_autumn_yield import monthly as pau_month
    from .spark_conversions import monthly as pyusd_month
    from .spark_rlusd_conversion import monthly as rlusd_month
    from .spark_susds_evidence import monthly as susds_month

    from .spark_indexed_replay import monthly as indexed_month
    from .spark_stable_scope import monthly as stable_month
    from .spark_reserve_replay import monthly as reserve_month

    if document.get("treasury") and not document["treasury"].get("errors"):
        replay = reserve_month(document)
        if replay:
            document["reserve_replay"] = replay


    for key, collect in (
        ("indexed_supply", indexed_month),
        ("stable_scope", stable_month),
        ("anchorage_receipt_interest", anchorage_month),
        ("maple_direct_receipt", maple_month),
        ("pau_susdc", pau_month),
        ("pyusd_conversion", pyusd_month),
        ("rlusd_conversion", rlusd_month),
        ("susds_evidence", susds_month),
    ):
        result = collect(document["cutoff"])
        if result:
            document[key] = result
    wallets = cash_config(review=True)["wallets"]
    document["curator_attribution"] = {}
    document["curator_attribution_errors"] = {}
    for spec in CURATORS:
        try:
            with localcontext() as ctx:
                ctx.prec = 100
                document["curator_attribution"][spec[0]] = curator_fees(
                    source, spec, owned_wallets=list(wallets[spec[1]]))
        except Exception as exc:
            document["curator_attribution_errors"][spec[0]] = type(exc).__name__
    from .spark_morpho_review import blue_chip, base_income
    document["blue_chip_usdt"] = blue_chip(document, source)
    if document["cutoff"] >= "2026-11-01" and "treasury" in document:
        from .spark_treasury import collect as treasury, OPS
        base = document["treasury"].get("gains", {}).get("morpho_base", {})
        if OPS not in base.get("inventory_bridge", {}).get("owners", []):
            document["treasury"] = treasury(source)
    document.pop("base_merkl", None)
    claim = base_income(document.get("treasury", {}))
    if claim:
        document["base_merkl"] = claim
    document["sde_cash"] = sde_cash(source, document)


def saved_daily_pins(conn, cutoff):
    from psycopg.rows import dict_row

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT DISTINCT ON (cutoff) cutoff,closing_pins FROM revenue_results WHERE prime='spark' AND cutoff BETWEEN %s AND %s ORDER BY cutoff,publication_order DESC",
            (cutoff.replace(day=1), cutoff),
        )
        return {str(row["cutoff"]): row["closing_pins"] for row in cur.fetchall()}


def complete_month(conn, cutoff, *, source=None, accounting_only=False, sde_cash_only=False, review_inputs=False):
    """Fill reporting gaps for one saved month; never replay or mutate MSC."""
    saved = store.read(conn, "spark", cutoff=cutoff)
    candidates = [
        r for r in spark_reporting_store.year_rows(conn, cutoff.year) if r["cutoff"] == str(cutoff)
    ]
    if not candidates:
        raise ValueError("No Spark reporting components for the requested month")
    old = max(candidates, key=lambda r: r["publication_order"])
    saved = saved or {
        "opening_pins": old["document"]["opening_pins"],
        "closing_pins": old["document"]["closing_pins"],
        "revision_id": old["revision_id"],
    }
    saved = deepcopy(saved)
    result = deepcopy(old["document"])
    for name in ("opening_pins", "closing_pins"):
        retained = result.get(name, {})
        if any(chain in saved[name] and saved[name][chain] != pin for chain, pin in retained.items()):
            raise ValueError("Existing reporting inputs use different source boundaries")
        # Reporting may already contain an independently certified new chain
        # that predates its addition to revenue_results. Preserve those pins;
        # absence in the older revenue row is not a conflicting boundary.
        saved[name].update(retained)
        result[name] = deepcopy(saved[name])
    # Older publications predate Robinhood coverage. Preserve every retained
    # chain boundary and independently certify only newly required chains.
    for name, day in (("opening_pins", cutoff.replace(day=1) - timedelta(days=1)), ("closing_pins", cutoff)):
        for chain in (*WETH, "avalanche_c", "robinhood"):
            if chain not in saved[name]:
                saved[name][chain] = certified_boundary(chain, day, _reorg_margin())
    prime = load_prime_by_id("spark")
    period = Period.from_month(
        Month(cutoff.year, cutoff.month),
        {Chain(k): v for k, v in saved["closing_pins"].items()},
        as_of=cutoff,
    )
    source = source or Source(
        prime, period, saved["opening_pins"], daily_pins=saved_daily_pins(conn, cutoff)
    )
    source.review_scope = review_inputs
    if review_inputs:
        add_review_inputs(result, source)
    if sde_cash_only or review_inputs:
        from .spark_sde_cash import collect as sde_cash
        result.update(opening_pins=deepcopy(saved["opening_pins"]), closing_pins=deepcopy(saved["closing_pins"]))
        if not review_inputs:
            result["sde_cash"] = sde_cash(source, old["document"])
        result["completion_source_revision"] = old["revision_id"]
        return result
    if accounting_only:
        # The emitted document must describe the same complete pin set as the
        # source, including any chain independently certified above.
        result.update(opening_pins=deepcopy(saved["opening_pins"]),
                      closing_pins=deepcopy(saved["closing_pins"]))
        from .spark_treasury import collect as treasury
        from .spark_ownership import collect as ownership
        result["treasury"] = treasury(source)
        result["ownership"] = ownership(source, retained=result)
        result["completion_source_revision"] = saved["revision_id"]
        return result
    return complete_document(old, source, source_revision=saved["revision_id"])


def complete_document(old, source, *, source_revision=None):
    """Extend one immutable monthly source using independently pinned reads."""
    from .spark_completion import collect as complete

    result = deepcopy(old["document"])
    for name in ("opening_pins", "closing_pins"):
        actual = getattr(source, name)
        if any(actual.get(chain) != pin for chain, pin in result.get(name, {}).items()):
            raise ValueError("Reporting source boundaries differ from the retained month")
        result[name] = actual
    result.update(
        complete(source, progress=lambda key: print(json.dumps({"stage": key}), flush=True))
    )
    from .allocation_revenue import SPARK_EXTRA
    from .financial_allocations import ALLOCATIONS
    from .spark_onchain import native_supply

    with localcontext() as ctx:
        ctx.prec = 60
        for spec in (*ALLOCATIONS["spark"], *SPARK_EXTRA):
            if spec.venue in ("S70", "S71", "S36"):
                result["native_supplies"][spec.venue] = native_supply(source, spec)
                result.get("errors", {}).pop("supply." + spec.venue, None)
        result["gains"]["morpho"] = gains(source, "morpho")
        result.get("errors", {}).pop("gains.morpho", None)
        from .spark_reconciliation import empty_avax_gain, net_sparklend_gain

        result["gains"]["avax"] = empty_avax_gain(source, result["gains"].get("avax", {}))
        result["gains"]["sparklend_nonstable"] = net_sparklend_gain(
            source,
            result["gains"].get("sparklend_nonstable", {}),
            result["statement_allocations"].get("sparklend.weth", {}),
            result["savings_interest"].get("S58", {}),
        )
    from .spark_monthly_income import collect as monthly_income

    income = monthly_income(
        source,
        result.get("amm_fees", {}),
        progress=lambda key: print(json.dumps({"stage": key}), flush=True),
    )
    result["issuer_income"] = income["issuer_income"]
    result["monthly_income_errors"] = income["monthly_income_errors"]
    if "anchorage.receipts" in income:
        result["statement_allocations"]["anchorage.receipts"] = income["anchorage.receipts"]
    result["extended_from"] = old["document"].get("extended_from", old["revision_id"])
    result["completion_source_revision"] = source_revision or old["revision_id"]
    from .spark_treasury import collect as treasury
    try:
        result["treasury"] = treasury(source)
    except Exception as exc:
        result["treasury"] = {"errors": {"collection": type(exc).__name__}}
    from .spark_ownership import collect as ownership
    try:
        result["ownership"] = ownership(source, retained=result)
    except Exception as exc:
        result["ownership"] = {"errors": {"collection": type(exc).__name__}}
    return result


def refresh_issuer_periods(conn, cutoff):
    """Append a new issuer-only source; preserve all other retained evidence."""
    from .issuer_periods import collect as collect_periods
    candidates = [r for r in spark_reporting_store.year_rows(conn, cutoff.year) if r["cutoff"] == str(cutoff)]
    old = max(candidates, key=lambda r: r["publication_order"], default=None)
    if not old:
        raise ValueError("Issuer completion requires a retained Spark month")
    result = deepcopy(old["document"])
    prime = load_prime_by_id("spark")
    period = Period.from_month(Month(cutoff.year, cutoff.month),
        {Chain(k): v for k, v in result["closing_pins"].items()}, as_of=cutoff)
    source = Source(prime, period, result["opening_pins"])
    for venue in prime.venues:
        if venue.incentive and venue.incentive.get("program") in ("pyusd", "rlusd"):
            program = venue.incentive["program"]
            previous = result.get("issuer_income", {}).get(program)
            row = collect_periods(source, venue)
            if previous:
                control = previous.get("formula_control")
                if control is None and previous.get("basis") != "issuer_observed_payment_period_daily_accrual.v1":
                    control = previous
                if control is not None:
                    row["formula_control"] = deepcopy(control)
            result.setdefault("issuer_income", {})[program] = row
    result["issuer_completion_source_revision"] = old["revision_id"]
    return result


def pending_issuer_dates(conn, end):
    """Finalize older month ends when the next issuer payment arrives."""
    latest = {}
    for r in spark_reporting_store.year_rows(conn, end.year):
        cutoff = date.fromisoformat(r["cutoff"])
        if cutoff > end or cutoff.day != calendar.monthrange(cutoff.year, cutoff.month)[1]:
            continue
        if cutoff not in latest or r["publication_order"] > latest[cutoff]["publication_order"]:
            latest[cutoff] = r
    return {cutoff for cutoff, r in latest.items() if any(
        p.get("basis") == "issuer_observed_payment_period_daily_accrual.v1" and p.get("status") == "partial"
        for p in r["document"].get("issuer_income", {}).values())}


def main():
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", type=date.fromisoformat)
    today = datetime.now(UTC).date()
    parser.add_argument(
        "--to", dest="end", type=date.fromisoformat, default=today - timedelta(days=1)
    )
    parser.add_argument("--schema-only", action="store_true")
    parser.add_argument(
        "--complete-only",
        action="store_true",
        help="Extend existing reporting months using retained source pins; no settlement replay",
    )
    parser.add_argument("--accounting-only", action="store_true",
        help="Refresh treasury and historical ownership inputs only; preserve existing native/issuer accruals and MSC")
    parser.add_argument("--sde-cash-only", action="store_true", help="Add authenticated SDE liquidity principal evidence; preserve other income inputs")
    parser.add_argument("--review-inputs", action="store_true", help="Refresh curator attribution, SDE principal, SKY staking receipts and treasury vault accruals")
    parser.add_argument("--issuer-periods-only", action="store_true", help="Refresh reporting payment-period accrual only, preserving all other inputs and MSC")
    args = parser.parse_args()
    if args.issuer_periods_only and (args.review_inputs or args.complete_only or args.accounting_only or args.sde_cash_only):
        parser.error("Select only one completion mode")
    if args.review_inputs and (args.sde_cash_only or args.accounting_only or args.complete_only):
        parser.error("Select only one completion mode")
    if args.sde_cash_only and (args.accounting_only or args.complete_only):
        parser.error("Select only one completion mode")
    start = args.start or args.end.replace(day=1) - timedelta(days=1)
    if not start <= args.end < today:
        parser.error("window must contain completed UTC days")
    versions = store.capture_versions()
    failed = False
    with connect(autocommit=True) as conn:
        store.apply_schema(conn)
        if args.schema_only:
            return
        requested = set(month_dates(start, args.end))
        pending = pending_issuer_dates(conn, args.end) - requested if args.start is None else set()
        for cutoff in sorted(requested | pending, reverse=True):
            try:
                issuer_only = args.issuer_periods_only or cutoff in pending
                document = refresh_issuer_periods(conn, cutoff) if issuer_only else (
                    complete_month(conn, cutoff, accounting_only=args.accounting_only, sde_cash_only=args.sde_cash_only, review_inputs=args.review_inputs)
                    if args.complete_only or args.accounting_only or args.sde_cash_only or args.review_inputs
                    else calculate(cutoff, daily_pins=saved_daily_pins(conn, cutoff),
                                   review_inputs=os.environ.get("SPARK_REPORTING_REVIEW_ENABLED") == "1")
                )
                revision = spark_reporting_store.publish(
                    conn,
                    document,
                    code_version=versions.code,
                    configuration_version=versions.configuration,
                )
                if os.environ.get("SPARK_BALANCE_SHEET_ENABLED") == "1" and not issuer_only:
                    from .balance_sheet_job import refresh

                    closing_revision, closing = refresh(conn, cutoff, versions.code)
                    print(
                        json.dumps({"cutoff": str(cutoff), "closing_revision": closing_revision,
                                    "closing_errors": closing["errors"]}), flush=True
                    )
                parts = [
                    document["reserve_fees"],
                    *(
                        row
                        for family in (
                            "curator_fees",
                            "gains",
                            "native_supplies",
                            "savings_interest",
                            "statement_allocations",
                            "amm_fees",
                            "issuer_income",
                        )
                        for row in document.get(family, {}).values()
                    ),
                ]
                parts.extend(document[key] for key in ("sky_staking", "steakhouse") if key in document)
                status = (
                    "partial"
                    if document["errors"]
                    or document.get("completion_errors")
                    or document.get("monthly_income_errors")
                    or document.get("sde_cash", {}).get("errors")
                    or document.get("curator_attribution_errors")
                    or document.get("treasury", {}).get("errors")
                    or document.get("ownership", {}).get("errors")
                    or any(part["status"] != "available" for part in parts)
                    else "succeeded"
                )
                print(
                    json.dumps(
                        {
                            "cutoff": str(cutoff),
                            "revision": revision,
                            "status": status,
                            "errors": document["errors"],
                        }
                    ),
                    flush=True,
                )
                failed |= bool(
                    document["errors"]
                    or document.get("completion_errors")
                    or document.get("monthly_income_errors")
                    or document.get("sde_cash", {}).get("errors")
                    or document.get("curator_attribution_errors")
                    or document.get("treasury", {}).get("errors")
                    or document.get("ownership", {}).get("errors")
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
