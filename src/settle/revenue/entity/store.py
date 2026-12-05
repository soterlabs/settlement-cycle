"""Atomic, append-only entity month bundles; source tables are read-only."""

from datetime import date

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..verification import canonical, digest

DDL = """CREATE TABLE IF NOT EXISTS reporting_entity_months (
 revision_id text PRIMARY KEY, publication_order bigserial UNIQUE,
 prime text NOT NULL, cutoff date NOT NULL, policy_version text NOT NULL,
 document jsonb NOT NULL, document_hash text NOT NULL, code_version text NOT NULL,
 computed_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS reporting_entity_latest
 ON reporting_entity_months(prime,cutoff,publication_order DESC);
 CREATE TABLE IF NOT EXISTS reporting_entity_attempts (
 prime text NOT NULL, cutoff date NOT NULL, attempted_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL, error_type text, revision_id text,
 PRIMARY KEY(prime,cutoff));"""


def publish(conn, document, code):
    from .project import validate_month

    validate_month(document)
    hashed = digest(document)
    revision = digest(dict(document_hash=hashed, code_version=code))
    conn.execute(
        """INSERT INTO reporting_entity_months
      (revision_id,prime,cutoff,policy_version,document,document_hash,code_version)
      VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            revision,
            document["prime"],
            document["cutoff"],
            document["policy_version"],
            Jsonb(document),
            hashed,
            code,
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


def year_rows(conn, prime, year, as_of, revisions=None):
    params = [prime, date(year, 1, 1), as_of]
    where = "prime=%s AND cutoff BETWEEN %s AND %s"
    if revisions is not None:
        where += " AND revision_id=ANY(%s)"
        params.append(revisions)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM reporting_entity_months WHERE "
            + where
            + " ORDER BY cutoff,publication_order",
            params,
        )
        return canonical(cur.fetchall())
