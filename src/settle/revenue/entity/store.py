"""Atomic, append-only entity month bundles; source tables are read-only."""

from datetime import date

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..verification import canonical, digest

DDL = """CREATE TABLE IF NOT EXISTS reporting_entity_months (
 revision_id text PRIMARY KEY, publication_order bigserial UNIQUE,
 prime text NOT NULL, cutoff date NOT NULL, policy_version text NOT NULL,
 document jsonb NOT NULL, document_hash text NOT NULL, code_version text NOT NULL,
 projection jsonb NOT NULL, projection_hash text NOT NULL,
 computed_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS reporting_entity_latest
 ON reporting_entity_months(prime,cutoff,publication_order DESC);
 CREATE TABLE IF NOT EXISTS reporting_entity_attempts (
 prime text NOT NULL, cutoff date NOT NULL, attempted_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL, error_type text, revision_id text,
 PRIMARY KEY(prime,cutoff));"""


def publish(conn, document, code):
    from .project import validate_month

    if document.get("accounting_reference") is not None:
        raise ValueError("Generated reference statements are read-only historical selections")
    if document.get("transaction_scan") is not None:
        from .transaction_scan import validate

        scan = validate(document["transaction_scan"])
        if any(scan[key] != document[key] for key in ("prime", "cutoff", "configuration_revision")):
            raise ValueError("Discovery evidence differs from its financial publication scope")
    validate_month(document)
    hashed = digest(document)
    projection = {
        k: v
        for k, v in document.items()
        if k not in {"events", "cash_evidence", "closing_positions", "transaction_scan"}
    }
    projection["capture_hash"] = digest(document["cash_evidence"])
    projected_hash = digest(projection)
    revision = digest(dict(document_hash=hashed, code_version=code))
    conn.execute(
        """INSERT INTO reporting_entity_months
      (revision_id,prime,cutoff,policy_version,document,document_hash,code_version,projection,projection_hash)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            revision,
            document["prime"],
            document["cutoff"],
            document["policy_version"],
            Jsonb(document),
            hashed,
            code,
            Jsonb(projection),
            projected_hash,
        ),
    )
    if (
        conn.execute(
            "SELECT document_hash FROM reporting_entity_months WHERE revision_id=%s", (revision,)
        ).fetchone()[0]
        != hashed
    ):
        raise ValueError("Entity publication digest differs")
    return revision


def year_rows(conn, prime, year, as_of, revisions=None, *, evidence=False, balance=False):
    params = [prime, date(year, 1, 1), as_of]
    where = "prime=%s AND cutoff BETWEEN %s AND %s"
    if balance:
        # Select the previous eligible month revision before DISTINCT ON.
        where += " AND projection->>'balance_publication_blocked' IS DISTINCT FROM 'true'"
    if revisions is not None:
        where += " AND revision_id=ANY(%s)"
        params.append(revisions)
    else:
        where += " AND (cutoff=(date_trunc('month',cutoff)+interval '1 month - 1 day')::date OR date_trunc('month',cutoff)=date_trunc('month',%s::date))"
        params.append(as_of)
    fields = (
        "*"
        if evidence
        else "revision_id,publication_order,prime,cutoff,policy_version,computed_at,document_hash,code_version,projection AS document,projection_hash"
    )
    distinct = "" if revisions is not None else "DISTINCT ON(date_trunc('month',cutoff)) "
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT "
            + distinct
            + fields
            + " FROM reporting_entity_months WHERE "
            + where
            + (
                " ORDER BY cutoff,publication_order"
                if revisions is not None
                else " ORDER BY date_trunc('month',cutoff),cutoff DESC,publication_order DESC"
            ),
            params,
        )
        return canonical(cur.fetchall())
