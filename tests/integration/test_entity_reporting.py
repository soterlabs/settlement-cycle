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


@pytest.mark.parametrize("prime", ["skybase", "osero", "obex", "keel"])
def test_reference_is_durable_and_evidence_is_not_misrepresented(database, monkeypatch, prime):
    import calendar

    from settle.revenue.entity.config import load
    from settle.revenue.entity.reference import document as reference_document

    monkeypatch.setattr("settle.api.revenue.today", lambda: date(2026, 10, 2))
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute(store.DDL)
        refs = []
        for month in range(1, 10):
            doc = reference_document(
                load(prime), date(2026, month, calendar.monthrange(2026, month)[1])
            )
            refs.append(store.publish(conn, doc, "reference-test"))
    monkeypatch.setattr(
        "requests.Session.send",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("Unexpected provider read")),
    )
    with ConnectionPool(database, min_size=1, max_size=2) as pool:
        with TestClient(create_app(reader=PostgresReader(pool, {}, [], 0))) as client:
            for path in ("statements", "cash-flow", "balance-sheet"):
                response = client.get(
                    f"/v3/reporting/{path}?prime={prime}&year=2026&cutoff=2026-09-30"
                )
                assert response.status_code == 200, response.text
                report = response.json()
                assert (
                    report["source_manifest"][refs[-1]]["accounting_reference"]["commit"]
                    == "6f937d8fb343de3b0f2a91d00c6f7c8af0d4ebb7"
                )
                if path == "statements":
                    assert report["statement_rows"]
            response = client.get(
                f"/v3/reporting/cash-flow/events?prime={prime}&month=2026-09&revision={refs[-1]}"
            )
            assert response.status_code == 409, response.text
            assert "reference" in response.json()["detail"]["message"]


def document():
    c = config()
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
