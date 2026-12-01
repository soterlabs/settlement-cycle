"""Append-only monitoring publications; no writes to settlement/revenue tables."""

from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..revenue.verification import canonical, digest


def apply_schema(conn):
    conn.execute((Path(__file__).resolve().parents[3] / "db/schema_monitoring.sql").read_text())


def read(conn, prime, cutoff, revision=None):
    with conn.cursor(row_factory=dict_row) as cur:
        query = "SELECT * FROM monitoring_results WHERE prime=%s AND cutoff=%s"
        args = [prime, cutoff]
        if revision:
            query += " AND revision=%s"
            args.append(revision)
        cur.execute(query + " ORDER BY publication_order DESC LIMIT 1", args)
        return canonical(cur.fetchone())


def attempt(conn, prime, cutoff):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT id,status,error_type,started_at,finished_at,revision FROM monitoring_attempts "
            "WHERE prime=%s AND cutoff=%s ORDER BY id DESC LIMIT 1",
            (prime, cutoff),
        )
        return canonical(cur.fetchone())


def evidence(conn, prime, cutoff):
    row = conn.execute(
        "SELECT document FROM monitoring_accounting_evidence WHERE prime=%s AND cutoff=%s "
        "ORDER BY publication_order DESC LIMIT 1",
        (prime, cutoff),
    ).fetchone()
    return row[0] if row else None


def publish(conn, document, capture):
    revision = digest(document)
    conn.execute(
        "INSERT INTO monitoring_results(revision,prime,cutoff,document,raw_capture) "
        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (revision, document["prime"], document["cutoff"], Jsonb(document), Jsonb(capture)),
    )
    return revision
