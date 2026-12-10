"""Frozen entity publications use the real database and read-only HTTP projections."""

from copy import deepcopy
from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from settle.api.app import PostgresReader, create_app
from settle.revenue.entity import store
from settle.revenue.entity.build import build
from settle.revenue.entity.project import known
from tests.integration.test_input_cache_postgres import database  # noqa:F401
from tests.unit.test_entity_reporting import OTHER, OWNER, config, event, evidence


def document(*, missing_opening=False):
    c = config()
    if missing_opening:
        c.pop("opening_earnings", None)
    c["venues"] = []
    c["noncash_venues"] = []
    c["cash_venue_ids"] = []
    c["ownership_pending"] = []
    values = {f"2026-{m:02}": known("100") for m in range(1, 13)}
    base = dict(
        prime="grove",
        as_of="2026-10-31",
        selection="retained-income",
        report_hash="b" * 64,
        lines=[dict(id="statement.net_revenue", label="Net revenue", values=values)],
    )
    return build(
        date(2026, 10, 31),
        c,
        base,
        None,
        evidence(c, [event(1, OTHER, OWNER, 15)]),
        None,
        known("10"),
    )


def test_unapproved_opening_retains_balance_revision_only(database, monkeypatch):  # noqa:F811
    monkeypatch.setattr("settle.api.revenue.today", lambda: date(2026, 11, 5))
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(store.DDL)
        first = store.publish(conn, document(), "approved-opening")
        blocked = document(missing_opening=True)
        assert blocked["balance_publication_blocked"] is True
        latest_cash = store.publish(conn, blocked, "awaiting-opening")

    params = {"prime": "grove", "year": 2026}
    with ConnectionPool(database, min_size=1, max_size=2) as pool:
        with TestClient(create_app(reader=PostgresReader(pool, {}, [], 0))) as client:
            balance = client.get("/v3/reporting/balance-sheet", params=params)
            cash = client.get("/v3/reporting/cash-flow", params=params)
            assert balance.status_code == cash.status_code == 200
            assert balance.json()["periods"][9]["revision"] == first
            assert cash.json()["periods"][9]["revision"] == latest_cash
            with psycopg.connect(database, autocommit=True) as conn:
                resumed = store.publish(conn, document(), "replacement-approved")
            latest = client.get("/v3/reporting/balance-sheet", params=params)
            assert latest.json()["periods"][9]["revision"] == resumed
            pinned = client.get(
                "/v3/reporting/balance-sheet",
                params={**params, "revision": balance.json()["selection"]},
            )
            assert pinned.json() == balance.json()


def test_frozen_entity_reports_idempotent_prime_scoped_and_immutable(database, monkeypatch):  # noqa:F811
    monkeypatch.setattr("settle.api.revenue.today", lambda: date(2026, 11, 5))
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(store.DDL)
        from settle.revenue.cash_flow.store import DDL as cash_ddl

        conn.execute(cash_ddl)
        doc = document()
        ref = store.publish(conn, doc, "test-code")
        assert store.publish(conn, doc, "test-code") == ref
        assert conn.execute("SELECT count(*) FROM reporting_entity_months").fetchone()[0] == 1
        from settle.revenue.entity.project import annual

        selected = annual(
            "grove",
            2026,
            date(2026, 11, 4),
            store.year_rows(conn, "grove", 2026, date(2026, 11, 4)),
            "income",
        )["selection"]

    def forbidden(*args, **kwargs):
        raise AssertionError("HTTP request attempted provider collection")

    monkeypatch.setattr("requests.Session.send", forbidden)
    with ConnectionPool(database, min_size=1, max_size=2) as pool:
        with TestClient(create_app(reader=PostgresReader(pool, {}, [], 0))) as client:
            for path in ["cash-flow", "balance-sheet", "statements"]:
                url = f"/v3/reporting/{path}?prime=grove&year=2026"
                if path == "statements":
                    url += "&revision=" + selected
                r = client.get(url)
                assert r.status_code == 200, r.text
                report = r.json()
                assert report["entity_reporting"] and report["prime"] == "grove"
                assert report["periods"][9]["revision"] == ref or path != "cash-flow"
                with psycopg.connect(database, autocommit=True) as conn:
                    changed = deepcopy(doc)
                    changed["limitations"].append("New reviewed source note")
                    store.publish(conn, changed, "test-code")
                retained = client.get(
                    url if path == "statements" else url + "&revision=" + report["selection"]
                )
                assert retained.status_code == 200, retained.text
                assert retained.json() == report
                assert client.get(url + "&cutoff=2026-11-05").status_code == 422
            r = client.get(
                f"/v3/reporting/cash-flow/events?prime=grove&month=2026-10&revision={ref}"
            )
            assert r.status_code == 200 and len(r.json()["events"]) == 1
            assert (
                client.get(
                    f"/v3/reporting/cash-flow/events?prime=spark&month=2026-10&revision={ref}"
                ).status_code
                == 404
            )
            assert (
                client.get(
                    f"/v3/reporting/cash-flow/balances?prime=grove&month=2026-09&revision={ref}"
                ).status_code
                == 404
            )


def native_fixture(prime, legacy=False):
    """Small synthetic protocol facts, independent of any workbook or export."""
    from settle.revenue.entity.build import row
    from settle.revenue.verification import digest

    doc = dict(
        schema_version="entity-month.v1",
        prime=prime,
        cutoff="2026-09-30",
        policy_version=prime + "-entity.events.v1",
        configuration_revision="b" * 64,
        income=[row("statement.net_income", "Net income", known("3"))],
        cash=[row("net-cash-change", "Net increase in cash and stablecoin balances", known("2"))],
        balance=[row("assets.total", "Total assets", known("4"))],
        source_cutoffs={k: "2026-09-30" for k in ["income", "cash", "balance"]},
        events=[],
        event_digest=digest([]),
        cash_evidence={"chains": {}},
        coverage={},
    )
    if prime in ("skybase", "keel"):
        doc["business_model"] = "demand_only"
    if legacy:
        # Old immutable DB revisions need only their retained metadata and cells.
        doc["accounting_reference"] = {
            "commit": "a" * 40,
            "source_kind": "approved_accounting_reference",
        }
    return doc


@pytest.mark.parametrize("prime", ["grove", "skybase", "keel", "osero", "obex"])
@pytest.mark.parametrize("legacy", [False, True])
def test_native_and_retained_legacy_selections_need_no_source_files(
    database,  # noqa:F811
    monkeypatch,
    prime,
    legacy,
):
    monkeypatch.setattr("settle.api.revenue.today", lambda: date(2026, 10, 2))
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(store.DDL)
        import calendar

        for month in range(1, 10):
            doc = native_fixture(prime, legacy)
            cutoff = f"2026-{month:02}-{calendar.monthrange(2026, month)[1]:02}"
            doc["cutoff"] = cutoff
            doc["source_cutoffs"] = {key: cutoff for key in ["income", "cash", "balance"]}
            if not legacy:
                ref = store.publish(conn, doc, "protocol-test")
            else:
                # Seed a pre-existing historical revision directly. The new
                # publisher must refuse to create new reference-backed reports.
                from psycopg.types.json import Jsonb

                from settle.revenue.verification import digest

                hashed = digest(doc)
                projection = {
                    k: v
                    for k, v in doc.items()
                    if k not in {"events", "cash_evidence", "closing_positions"}
                }
                projection["capture_hash"] = digest(doc["cash_evidence"])
                ref = digest(dict(document_hash=hashed, code_version="legacy-protocol-test"))
                conn.execute(
                    """INSERT INTO reporting_entity_months
                    (revision_id,prime,cutoff,policy_version,document,document_hash,code_version,projection,projection_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        ref,
                        prime,
                        cutoff,
                        doc["policy_version"],
                        Jsonb(doc),
                        hashed,
                        "legacy-protocol-test",
                        Jsonb(projection),
                        digest(projection),
                    ),
                )
    monkeypatch.setattr(
        "requests.Session.send",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("HTTP projection must not read providers")
        ),
    )
    with ConnectionPool(database, min_size=1, max_size=2) as pool:
        with TestClient(create_app(reader=PostgresReader(pool, {}, [], 0))) as client:
            for path in ["statements", "cash-flow", "balance-sheet"]:
                response = client.get(
                    f"/v3/reporting/{path}?prime={prime}&year=2026&cutoff=2026-09-30"
                )
                assert response.status_code == 200, response.text
                selected = response.json()
                assert ("accounting_reference" in selected["source_manifest"][ref]) == legacy
                assert selected["periods"][8]["revision"] == ref
            response = client.get(
                f"/v3/reporting/cash-flow/events?prime={prime}&month=2026-09&revision={ref}"
            )
            assert response.status_code == (409 if legacy else 200), response.text


def test_discovery_is_durable_without_financial_publication_and_keeps_projection_small(database):  # noqa:F811
    from datetime import UTC, datetime

    from settle.revenue.entity.scan_transactions import DDL, record
    from settle.revenue.entity.transaction_scan import analyze
    from settle.revenue.verification import digest
    from tests.unit.test_reporting_transaction_scan import USDC, fixture, transfer

    c, chains, events = fixture()
    # Align a real test document's scope; no provider/network calls occur.
    doc = document()
    c["revision"] = doc["configuration_revision"]
    e = transfer(1, USDC, 123)
    from dataclasses import replace

    events.append(replace(e, block_time=int(datetime(2026, 10, 7, tzinfo=UTC).timestamp())))
    report = analyze(c, date(2026, 10, 1), date(2026, 10, 31), chains)
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(DDL)
        conn.execute(store.DDL)
        revision = record(conn, report, "scan-test")
        assert record(conn, report, "scan-test") == revision
        assert conn.execute("SELECT count(*) FROM reporting_entity_months").fetchone()[0] == 0
        saved = conn.execute(
            "SELECT document,document_hash FROM reporting_transaction_scans"
        ).fetchone()
        assert saved[0] == report and digest(saved[0]) == saved[1]
        baseline = {k: deepcopy(doc[k]) for k in ("income", "cash", "balance")}
        doc["transaction_scan"] = report
        store.publish(conn, doc, "scan-test")
        full, projected = conn.execute(
            "SELECT document,projection FROM reporting_entity_months"
        ).fetchone()
        assert full["transaction_scan"] == report and "transaction_scan" not in projected
        assert {k: full[k] for k in baseline} == baseline
        wrong = deepcopy(doc)
        wrong["transaction_scan"]["cutoff"] = "2026-09-30"
        wrong["transaction_scan"]["evidence_hash"] = digest(
            {k: v for k, v in wrong["transaction_scan"].items() if k != "evidence_hash"}
        )
        with pytest.raises(ValueError, match="scope"):
            store.publish(conn, wrong, "scan-test")

        conn.execute(
            "UPDATE reporting_transaction_scans SET document = document || %s::jsonb",
            ('{"cutoff":"2026-09-30"}',),
        )
        with pytest.raises(ValueError, match="Stored discovery hash"):
            record(conn, report, "scan-test")


def test_dashboard_projection_is_immutable_and_lookup_is_scoped(database):
    import gzip
    import json

    from settle.revenue import dashboard_publications as dashboard

    prime, year, view, as_of = "spark", 2026, "cash-flow", date(2026, 9, 30)
    original = dict(prime=prime, year=year, as_of=str(as_of), selection="source-selection",
                    periods=[{}] * 12, lines=[{"value": "3"}],
                    noncash_savings={"detail": "deferred"})
    first, body = dashboard.project(original, prime, year, view, as_of)
    assert "noncash_savings" not in json.loads(gzip.decompress(body))["report"]
    with psycopg.connect(database, autocommit=True) as conn, ConnectionPool(database) as pool:
        conn.execute(dashboard.DDL)
        dashboard.publish(conn, prime, year, view, as_of, first, body, "inputs-1")
        changed = original | {"lines": [{"value": "4"}]}
        second, body_2 = dashboard.project(changed, prime, year, view, as_of)
        dashboard.publish(conn, prime, year, view, as_of, second, body_2, "inputs-2")
        with TestClient(create_app(reader=PostgresReader(pool, {}, [], 0))) as client:
            url = f"/v3/reporting/dashboard/{prime}/{year}/{view}"
            latest = client.get(url + "/latest").json()
            assert latest["revision"] == second
            assert "report" not in latest
            pinned = client.get(url + f"/{first}")
            assert pinned.status_code == 200 and pinned.json()["report"]["lines"] == [{"value": "3"}]
            assert client.get(url + f"/{first}", headers={"If-None-Match": pinned.headers["etag"]}).status_code == 304
            assert client.get(f"/v3/reporting/dashboard/grove/{year}/{view}/{first}").status_code == 404

        old_day = date(2026, 8, 31)
        older, old_body = dashboard.project(original | {"as_of": str(old_day)}, prime, year, view, old_day)
        dashboard.publish(conn, prime, year, view, old_day, older, old_body, "old")
        assert dashboard.read(conn, prime, year, view)["revision"] == second
