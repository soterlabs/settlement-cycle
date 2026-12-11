"""Append-only, reporting-only closing evidence. Never writes MSC tables."""

import re
from datetime import UTC, date, datetime, time
from decimal import Decimal, localcontext

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .verification import canonical, digest

DDL = """CREATE TABLE IF NOT EXISTS reporting_balance_sheet_snapshots (
 revision_id text PRIMARY KEY, publication_order bigserial UNIQUE,
 prime text NOT NULL, cutoff date NOT NULL, document jsonb NOT NULL,
 document_hash text NOT NULL, code_version text NOT NULL,
 computed_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS reporting_balance_sheet_snapshot_dates
 ON reporting_balance_sheet_snapshots(prime,cutoff,publication_order DESC);"""


def validate(document):
    if (
        document.get("schema_version") != "spark-closing-stocks.v1"
        or document.get("prime") != "spark"
    ):
        raise ValueError("Stock scope differs")
    if document.get("proof_hash") != digest(
        {k: v for k, v in document.items() if k != "proof_hash"}
    ):
        raise ValueError("Stock evidence hash differs")
    cutoff = date.fromisoformat(document["cutoff"])
    if cutoff.year != 2026:
        raise ValueError("Stock year differs")
    target = int(datetime.combine(cutoff, time.max, UTC).timestamp())
    for pin in document["pins"].values():
        if (
            not isinstance(pin["block"], int)
            or pin["block"] < 0
            or not re.fullmatch(r"0x[0-9a-fA-F]{64}", pin["hash"])
        ):
            raise ValueError("Invalid chain pin")
        if (
            not pin.get("before_first_block")
            and not pin["timestamp"] <= target < pin["successor_timestamp"]
        ):
            raise ValueError("Closing boundary differs")
        if pin.get("before_first_block") and (
            pin["block"] != 0 or pin["successor_timestamp"] <= target
        ):
            raise ValueError("Invalid pre-genesis boundary")
    for read in document["reads"]:
        if (
            read["chain"] not in document["pins"]
            or read["method"] not in {"eth_call", "eth_getCode", "eth_getBalance"}
            or not isinstance(read["result"], str)
            or not re.fullmatch(r"0x[0-9a-fA-F]*", read["result"])
        ):
            raise ValueError("Invalid raw evidence")
    for family in ["positions", "liabilities", "extra_assets", "debt"]:
        for row in (
            {"sky_debt": document["sky_debt"]} if family == "debt" else document[family]
        ).values():
            if row["status"] == "available":
                value = Decimal(row["value"])
                if not value.is_finite() or value < 0:
                    raise ValueError("Invalid closing stock")
                if row.get("quality") not in {"supported", "estimate"}:
                    raise ValueError("Invalid stock quality")
                if any(
                    not isinstance(i, int) or i < 0 or i >= len(document["reads"])
                    for i in row.get("read_indices", [])
                ):
                    raise ValueError("Invalid evidence reference")
            elif row["status"] != "unavailable" or row["value"] is not None:
                raise ValueError("Stock availability differs")
    for venue, row in document["ownership"].items():
        with localcontext() as ctx:
            ctx.prec = 100
            gross, sky, prime = (
                Decimal(row[k]) for k in ["gross_value", "sky_value", "prime_value"]
            )
            fees = Decimal(row.get("excluded_sky_fees", "0"))
            if fees and (
                venue != "S62"
                or document.get("accounting", {}).get("schema_version") != "spark-bs-accounting.v2"
            ):
                raise ValueError("Unsupported exclusion of closing fees")
            if (
                not all(v.is_finite() for v in (gross, sky, prime, fees))
                or min(gross, sky, prime, fees) < 0
                or abs(gross - sky - prime - fees) > Decimal("1e-70")
            ):
                raise ValueError("Stock ownership does not reconcile")
    if (
        document["positions"].get("S23", {}).get("basis")
        == "reviewed_loan_route_cash_principal_not_escrow_balance"
        and "anchorage_principal" not in document
    ):
        raise ValueError("Missing Anchorage principal proof")
    if "anchorage_principal" in document:
        from .anchorage_principal import validate as validate_anchorage

        validate_anchorage(document)
    if "savings_control" in document:
        from .balance_sheet_controls import validate as validate_control

        validate_control(document["savings_control"], document)
    if "accounting" in document:
        from .balance_sheet_accounting import validate as validate_accounting

        validate_accounting(document)
    if "arkis_investment" in document:
        from .balance_sheet_accounting import validate_arkis

        validate_arkis(
            document["arkis_investment"], document["pins"]["ethereum"]["block"], confirmed=True
        )
    if "psm_ownership" in document:
        from .balance_sheet_accounting import PSMS, validate_psm_offset

        offsets = document["psm_ownership"]
        if set(offsets) != set(PSMS):
            raise ValueError("Incomplete PSM closing ownership")
        for key, row in offsets.items():
            validate_psm_offset(document, key, row, cutoff)
    if "sky_direct_debt_replayed" in document:
        from .balance_sheet_accounting import project_retained_debt

        if document["sky_direct_debt_replayed"] is not True:
            raise ValueError("Invalid Sky-direct debt replay marker")
        project_retained_debt(document)
    if "subproxy_fee_stocks" in document:
        from .spark_subproxy_fee_stocks import validate as validate_subproxy_fees

        validate_subproxy_fees(document)
    if "genesis_capital" in document:
        from .spark_genesis_capital import validate as validate_genesis

        validate_genesis(document["genesis_capital"], document["pins"]["ethereum"]["block"])
    if "opening_equity" in document:
        from .spark_opening_equity import validate as validate_opening_equity

        validate_opening_equity(document["opening_equity"])
    if "bridge_stocks" in document:
        from .spark_bridge_stocks import validate as validate_bridges
        validate_bridges(document["bridge_stocks"], document["cutoff"])
    if "msc_ledger" in document:
        from .msc_gross_ledger import validate as validate_msc

        if document["msc_ledger"]["cutoff"] != document["cutoff"]:
            raise ValueError("Gross MSC cutoff differs")
        validate_msc(document["msc_ledger"])
    return document


def publish(conn, document, code):
    validate(document)
    if document.get("opening_equity"):
        from .spark_opening_equity import POLICY

        if document["opening_equity"] != POLICY:
            raise ValueError("Historical opening equity is read-only, not a new publication input")
    conn.execute(DDL)
    hashed = digest(document)
    revision = digest({"document_hash": hashed, "code_version": code})
    conn.execute(
        "INSERT INTO reporting_balance_sheet_snapshots(revision_id,prime,cutoff,document,document_hash,code_version) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (revision, "spark", document["cutoff"], Jsonb(document), hashed, code),
    )
    return revision


def year_rows(conn, year, revisions=None, as_of=None):
    if not conn.execute("SELECT to_regclass('reporting_balance_sheet_snapshots')").fetchone()[0]:
        return []
    params = ["spark", f"{year}-01-01", str(as_of) if as_of else f"{year}-12-31"]
    clause = ""
    if revisions is not None:
        clause = " AND revision_id=ANY(%s)"
        params.append(revisions)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT DISTINCT ON(cutoff) * FROM reporting_balance_sheet_snapshots WHERE prime=%s AND cutoff BETWEEN %s AND %s"
            + clause
            + " ORDER BY cutoff,publication_order DESC",
            params,
        )
        rows = canonical(cur.fetchall())
    for row in rows:
        if (
            digest(row["document"]) != row["document_hash"]
            or row["cutoff"] != row["document"]["cutoff"]
        ):
            raise ValueError("Stock publication differs")
        if row["revision_id"] != digest(
            {"document_hash": row["document_hash"], "code_version": row["code_version"]}
        ):
            raise ValueError("Stock revision identity differs")
        validate(row["document"])
    return rows
