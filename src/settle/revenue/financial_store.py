"""Persist/replay derived financial metrics without provider calls or source writes."""
from __future__ import annotations

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .financial import POLICY_VERSION, SUPPORTED_POLICIES, build
from .verification import canonical, digest


def publish(conn, source):
    document = build(source)
    revision = digest({'source_revision': source['revision_id'], 'source_hash': source['result_hash'],
                       'policy_version': POLICY_VERSION})
    hashed = digest(document)
    conn.execute('''INSERT INTO reporting_financial_results
        (revision_id,source_revision,source_order,prime,cutoff,policy_version,document,document_hash)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
        (revision, source['revision_id'], source['publication_order'], source['prime'], source['cutoff'],
         POLICY_VERSION, Jsonb(document), hashed))
    saved = conn.execute('SELECT document_hash FROM reporting_financial_results WHERE revision_id=%s', (revision,)).fetchone()
    if saved[0] != hashed:
        raise ValueError('Financial policy changed without a new version')
    attempt(conn, source, 'succeeded')
    return revision


def attempt(conn, source, status, error_type=None):
    conn.execute('''INSERT INTO reporting_financial_attempts
        (source_revision,policy_version,prime,status,error_type) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (source_revision,policy_version) DO UPDATE SET
        attempted_at=NOW(),status=EXCLUDED.status,error_type=EXCLUDED.error_type''',
        (source['revision_id'], POLICY_VERSION, source['prime'], status, error_type))


def read(conn, prime, *, cutoff=None, source_revision=None, revision=None):
    clauses, params = ['prime=%s', 'policy_version = ANY(%s)'], [prime, list(SUPPORTED_POLICIES) if revision else [POLICY_VERSION]]
    for field, value in (('cutoff', cutoff), ('source_revision', source_revision), ('revision_id', revision)):
        if value is not None:
            clauses.append(field + '=%s')
            params.append(value)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute('SELECT * FROM reporting_financial_results WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY cutoff DESC,source_order DESC,publication_order DESC LIMIT 1', params)
        row = cur.fetchone()
    return canonical(row) if row else None


def year_rows(conn, prime, year, *, revisions=None, policy_version=POLICY_VERSION, include_rwa=False, include_spark_fees=False):
    if policy_version not in SUPPORTED_POLICIES:
        raise ValueError("Unknown financial policy")
    with conn.cursor(row_factory=dict_row) as cur:
        if revisions is not None:
            cur.execute('''SELECT f.*, EXISTS(SELECT 1 FROM revenue_results r
                WHERE r.prime=f.prime AND r.cutoff=f.cutoff AND r.publication_order>f.source_order) AS source_lag
                FROM reporting_financial_results f WHERE prime=%s AND policy_version=%s
                AND revision_id = ANY(%s)''', (prime, policy_version, revisions))
        else:
            cur.execute('''SELECT DISTINCT ON (f.cutoff) f.*, EXISTS(SELECT 1 FROM revenue_results r
                WHERE r.prime=f.prime AND r.cutoff=f.cutoff AND r.publication_order>f.source_order) AS source_lag
                FROM reporting_financial_results f
                WHERE f.prime=%s AND f.policy_version=%s AND f.cutoff >= %s AND f.cutoff <= %s
                ORDER BY f.cutoff,f.source_order DESC,f.publication_order DESC''',
                (prime, policy_version, f'{year}-01-01', f'{year}-12-31'))
        rows = cur.fetchall()
        if include_spark_fees and prime == 'spark' and rows:
            cur.execute('''SELECT revision_id,result_hash,opening_pins,closing_pins,
                result->'psm3_susds_appreciation' AS psm3_income,
                jsonb_path_query_array(result, '$.venue_breakdown[*].venue_id') AS msc_venue_ids,
                (SELECT jsonb_agg(jsonb_build_object('venue_id',item->'venue_id','tw_avg_value',item->'tw_avg_value'))
                 FROM jsonb_array_elements(COALESCE(result->'venue_breakdown','[]'::jsonb) ||
                      COALESCE(result->'reporting_only_breakdown',result->'display_only_breakdown','[]'::jsonb)) AS item) AS allocations,
                jsonb_path_query_array(result, '$.venue_breakdown[*] ? (@.venue_id == "S70" || @.venue_id == "S71" || @.venue_id == "S24" || @.venue_id == "S25" || @.venue_id == "S61" || @.venue_id == "S62" || @.venue_id == "S66")') ||
                CASE WHEN result ? 'reporting_only_breakdown' THEN
                    jsonb_path_query_array(result, '$.reporting_only_breakdown[*] ? (@.venue_id == "S70" || @.venue_id == "S71" || @.venue_id == "S24" || @.venue_id == "S25" || @.venue_id == "S61" || @.venue_id == "S62" || @.venue_id == "S66")')
                ELSE jsonb_path_query_array(result, '$.display_only_breakdown[*] ? (@.venue_id == "S70" || @.venue_id == "S71" || @.venue_id == "S24" || @.venue_id == "S25" || @.venue_id == "S61" || @.venue_id == "S62" || @.venue_id == "S66")') END AS rows,
                jsonb_path_query_array(result, '$.venue_views.reporting[*] ? (@.venue_id == "S70" || @.venue_id == "S71" || @.venue_id == "S24" || @.venue_id == "S25" || @.venue_id == "S61" || @.venue_id == "S62" || @.venue_id == "S66")') AS views,
                jsonb_path_query_array(result, '$.venue_views.reporting[*] ? (@.venue_id == "S23" || @.venue_id == "S19" || @.venue_id == "S20" || @.venue_id == "S21" || @.venue_id == "S22")') AS statement_views,
                COALESCE((result->>'v4_lp_fees_in_revenue')::boolean, false) AS v4_fees_in_msc
                FROM revenue_results WHERE prime=%s AND revision_id = ANY(%s)''',
                (prime, [row['source_revision'] for row in rows]))
            sources = {source['revision_id']: source for source in cur.fetchall()}
            for row in rows:
                source = sources.get(row['source_revision'])
                if source:
                    row.update(spark_psm3_source_hash=source['result_hash'],spark_psm3_income=source['psm3_income'],spark_fee_source_hash=source['result_hash'], spark_fee_source_rows=[r for r in source['rows'] if r.get('venue_id') in ('S70','S71')],
                               spark_amm_source_hash=source['result_hash'],
                               spark_amm_source_rows=[r for r in source['rows'] if r.get('venue_id') in ('S24','S25','S61','S62','S66')],
                               spark_v4_fees_in_msc=bool(source.get('v4_fees_in_msc')),
                               spark_fee_source_views=source['views'], spark_allocation_rows=source['allocations'],
                               spark_fee_msc_venues=source.get('msc_venue_ids') or [],
                               spark_statement_source_views=source['statement_views'],
                               spark_statement_opening_pins=source['opening_pins'],spark_statement_closing_pins=source['closing_pins'])
        if include_rwa and prime == 'grove' and rows:
            # One extra query in the same repeatable-read transaction. Extract
            # only the two reviewed rows, not entire daily result documents.
            cur.execute('''SELECT revision_id,result_hash,
                jsonb_path_query_array(result, '$.venue_breakdown[*] ? (@.venue_id == "E7" || @.venue_id == "E8")') AS rows,
                jsonb_path_query_array(result, '$.venue_views.reporting[*] ? (@.venue_id == "E7" || @.venue_id == "E8")') AS views
                FROM revenue_results WHERE prime=%s AND revision_id = ANY(%s)''',
                (prime, [row['source_revision'] for row in rows]))
            sources = {source['revision_id']: source for source in cur.fetchall()}
            for row in rows:
                source = sources.get(row['source_revision'])
                if source:
                    row.update(rwa_source_hash=source['result_hash'], rwa_source_rows=source['rows'],
                               rwa_source_views=source['views'])
        return canonical(rows)


def publish_revision(conn, prime, revision):
    from . import store
    source = store.read(conn, prime, revision=revision)
    try:
        with conn.transaction():
            publish(conn, source)
        return 'succeeded'
    except Exception as exc:
        with conn.transaction():
            attempt(conn, source, 'failed', type(exc).__name__)
        return 'failed'
