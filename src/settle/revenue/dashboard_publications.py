"""Immutable annual dashboard projections from retained reporting publications."""

import gzip
import hashlib
import json
from datetime import date

from psycopg.rows import dict_row

from .verification import PRIMES, digest

YEAR = 2026
VIEWS = ("income", "balance-sheet", "cash-flow")
PROJECTION_VERSION = "dashboard-report.v1"
COMMON_FIELDS = {
    "schema_version",
    "policy_version",
    "prime",
    "year",
    "scope",
    "as_of",
    "periods",
    "lines",
    "total_label",
    "source_manifest",
    "selection",
    "entity_reporting",
    "business_model",
    "totals_through",
    "report_hash",
    "methodology",
    "source_lag_periods",
}
VIEW_FIELDS = {
    "income": {
        "perimeter",
        "offchain_positions",
        "archive_income",
        "expense_input_revision",
        "shared_expense_input",
        "pending_expense_inputs",
        "statement_rows",
        "display_decimals",
        "revenue_perimeter",
        "limitations",
    },
    "balance-sheet": set(),
    "cash-flow": {"monthly_coverage", "source_note"},
}
DDL = """
CREATE TABLE IF NOT EXISTS reporting_dashboard_publications (
    revision text PRIMARY KEY, prime text NOT NULL, year integer NOT NULL,
    view text NOT NULL, as_of date NOT NULL, body_gzip bytea NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS reporting_dashboard_latest (
    prime text NOT NULL, year integer NOT NULL, view text NOT NULL,
    revision text NOT NULL REFERENCES reporting_dashboard_publications(revision),
    inputs text NOT NULL, PRIMARY KEY (prime, year, view)
);
"""


def project(document, prime, year, view, as_of):
    if prime not in PRIMES or year != YEAR or view not in VIEWS:
        raise ValueError("Invalid dashboard scope")
    if (document.get("prime"), document.get("year"), document.get("as_of")) != (
        prime,
        year,
        str(as_of),
    ):
        raise ValueError("Dashboard projection source identity differs")
    if (
        not isinstance(document.get("selection"), str)
        or not document["selection"]
        or not document.get("lines")
        or len(document.get("periods", [])) != 12
    ):
        raise ValueError("Dashboard projection source is incomplete")
    if (
        view == "income"
        and prime == "spark"
        and not (
            isinstance(document.get("shared_expense_input"), dict)
            and document["shared_expense_input"].get("revision_id")
            and document["shared_expense_input"].get("snapshot")
        )
    ):
        raise ValueError("Spark Income needs its pinned expense input")
    fields = COMMON_FIELDS | VIEW_FIELDS[view]
    report = {key: value for key, value in document.items() if key in fields}
    envelope = dict(schema_version=PROJECTION_VERSION, view=view, report=report)
    body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(body).hexdigest(), gzip.compress(body, compresslevel=5, mtime=0)


def read(conn, prime, year, view, revision=None):
    cols = "p.revision, p.as_of, p.published_at"
    with conn.cursor(row_factory=dict_row) as cur:
        if revision is None:
            return cur.execute(
                f"""SELECT {cols}, l.inputs
                FROM reporting_dashboard_latest l
                JOIN reporting_dashboard_publications p USING (revision)
                WHERE l.prime=%s AND l.year=%s AND l.view=%s""",
                (prime, year, view),
            ).fetchone()
        return cur.execute(
            f"""SELECT {cols}, body_gzip FROM reporting_dashboard_publications p
            WHERE prime=%s AND year=%s AND view=%s AND revision=%s""",
            (prime, year, view, revision),
        ).fetchone()


def publish(conn, prime, year, view, as_of, revision, body, inputs):
    with conn.transaction():
        conn.execute(
            """INSERT INTO reporting_dashboard_publications
            (revision, prime, year, view, as_of, body_gzip) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (revision) DO NOTHING""",
            (revision, prime, year, view, as_of, body),
        )
        conn.execute(
            """INSERT INTO reporting_dashboard_latest (prime,year,view,revision,inputs)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (prime,year,view)
            DO UPDATE SET revision=EXCLUDED.revision, inputs=EXCLUDED.inputs
            WHERE (SELECT as_of FROM reporting_dashboard_publications WHERE revision=reporting_dashboard_latest.revision)
                <= (SELECT as_of FROM reporting_dashboard_publications WHERE revision=EXCLUDED.revision)""",
            (prime, year, view, revision, inputs),
        )


def fingerprint(conn, prime, view, as_of: date, publisher_version, expense_revision):
    if prime == "spark":
        tables = {
            "income": (
                "reporting_financial_results",
                "revenue_results",
                "reporting_spark_components",
            ),
            "balance-sheet": (
                "revenue_results",
                "reporting_cash_flow_publications",
                "reporting_spark_components",
                "reporting_balance_sheet_snapshots",
            ),
            "cash-flow": ("reporting_cash_flow_publications",),
        }[view]
    else:
        tables = ("reporting_entity_months",)
        if view == "income":
            tables += ("reporting_financial_results", "revenue_results")
    revisions = {}
    for table in tables:
        # Only the hardcoded reporting inputs above are interpolated.
        if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is not None:
            clause = "" if table == "reporting_spark_components" else "prime=%s AND "
            params = () if not clause else (prime,)
            revisions[table] = conn.execute(
                f"""SELECT count(*), max(publication_order) FROM {table}
                WHERE {clause}cutoff BETWEEN %s AND %s""",
                (*params, date(as_of.year, 1, 1), as_of),
            ).fetchone()
    return digest([PROJECTION_VERSION, publisher_version, str(as_of), expense_revision, revisions])
