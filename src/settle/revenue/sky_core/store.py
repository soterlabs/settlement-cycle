"""Atomic, append-only Sky Core month documents; reads never recompute.

Mirrors the entity store (``reporting_entity_months``): a month document's
``revision_id = digest(document_hash, code_version)``; publishing identical
content is idempotent; rows never mutate, corrections append. The writer is
the CLI job (``python -m settle.revenue.sky_core.job``); HTTP readers use
``year_rows`` in repeatable-read read-only transactions.
"""

from __future__ import annotations

from datetime import date

from psycopg.rows import dict_row

from ..verification import canonical, digest

DDL = """CREATE TABLE IF NOT EXISTS reporting_sky_core_months (
 revision_id text PRIMARY KEY, publication_order bigserial UNIQUE,
 kind text NOT NULL, month date NOT NULL, policy_version text NOT NULL,
 document jsonb NOT NULL, document_hash text NOT NULL, code_version text NOT NULL,
 computed_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS reporting_sky_core_latest
 ON reporting_sky_core_months(kind, month, publication_order DESC);
 CREATE TABLE IF NOT EXISTS reporting_sky_core_attempts (
 kind text NOT NULL, month date NOT NULL, attempted_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL, error_type text, revision_id text,
 PRIMARY KEY(kind, month));"""


def validate_month(doc: dict) -> None:
    from .importer import DOC_SCHEMA, POLICY_VERSION

    if doc.get("schema_version") != DOC_SCHEMA:
        raise ValueError("Unexpected Sky Core month schema")
    if doc.get("policy_version") != POLICY_VERSION:
        raise ValueError("Unexpected Sky Core policy version")
    if doc.get("kind") not in ("income", "balance", "cash_flow"):
        raise ValueError("Unexpected Sky Core statement kind")
    if not isinstance(doc.get("month"), str) or len(doc["month"]) != 7:
        raise ValueError("Sky Core month must be YYYY-MM")
    rows = doc.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Sky Core month has no rows")
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Sky Core month has duplicate line ids")
    for r in rows:
        if r.get("metric") is not None:
            m = r["metric"]
            if m.get("status") == "available" and m.get("value") is None:
                raise ValueError(f"Available metric without value: {r['id']}")
            if m.get("status") != "available" and m.get("value") is not None:
                raise ValueError(f"Unavailable metric with value: {r['id']}")


def publish(conn, document: dict, code: str) -> str:
    validate_month(document)
    hashed = digest(document)
    revision = digest(dict(document_hash=hashed, code_version=code))
    conn.execute(
        """
        INSERT INTO reporting_sky_core_months
            (revision_id, kind, month, policy_version, document, document_hash, code_version)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (revision_id) DO NOTHING
        """,
        (
            revision,
            document["kind"],
            date(int(document["month"][:4]), int(document["month"][5:7]), 1),
            document["policy_version"],
            _jsonb(document),
            hashed,
            code,
        ),
    )
    row = conn.execute(
        "SELECT document, document_hash FROM reporting_sky_core_months WHERE revision_id=%s",
        (revision,),
    ).fetchone()
    if row is None or digest(_plain(row[0])) != row[1]:
        raise ValueError("Sky Core publication digest differs")
    return revision


def attempt(conn, kind: str, month: str, status: str, error_type: str | None, revision: str | None) -> None:
    conn.execute(
        """
        INSERT INTO reporting_sky_core_attempts (kind, month, status, error_type, revision_id)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (kind, month) DO UPDATE
        SET attempted_at = now(), status = EXCLUDED.status,
            error_type = EXCLUDED.error_type, revision_id = EXCLUDED.revision_id
        """,
        (kind, date(int(month[:4]), int(month[5:7]), 1), status, error_type, revision),
    )


def year_rows(conn, kind: str, year: int, revisions: list[str] | None = None) -> list[dict]:
    """Latest month documents of ``kind`` in ``year`` (or the pinned set)."""
    params: list = [kind, date(year, 1, 1), date(year, 12, 31)]
    where = "kind=%s AND month BETWEEN %s AND %s"
    if revisions is not None:
        where += " AND revision_id=ANY(%s)"
        params.append(revisions)
    distinct = "" if revisions is not None else "DISTINCT ON (month) "
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""
            SELECT {distinct}revision_id, kind, to_char(month, 'YYYY-MM') AS month,
                   policy_version, document, document_hash, code_version, computed_at,
                   publication_order
            FROM reporting_sky_core_months
            WHERE {where}
            {"ORDER BY month, publication_order DESC" if revisions is None else "ORDER BY month"}
            """,
            params,
        )
        return canonical(cur.fetchall())


def _jsonb(document: dict):
    from psycopg.types.json import Jsonb

    return Jsonb(document)


def _plain(value):
    return value
