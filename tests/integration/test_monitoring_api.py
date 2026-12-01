"""Monitoring revisions, imports, retries and HTTP against isolated PostgreSQL."""

import json
from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from settle.api import revenue
from settle.api.app import PostgresReader, create_app
from settle.monitoring import store, worker
from settle.revenue.verification import digest
from tests.integration.test_input_cache_postgres import database  # noqa: F401
from tests.unit.test_monitoring import capture, evidence


def test_monitoring_worker_reuses_capture_and_updates_accounting(database, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.setattr(worker, "configuration", lambda p: ({}, "config"))
    monkeypatch.setattr(worker.revenue_store, "read", lambda *a, **k: None)
    raw = capture() | {
        "collector_version": worker.COLLECTOR_VERSION,
        "configuration_hash": "config",
        "pins": {},
        "errors": [],
        "scope": "test",
    }
    calls = []

    def collect(*args):
        calls.append(args)
        return raw

    first = worker.run_day("grove", date(2026, 11, 1), collector=collect)
    again = worker.run_day("grove", date(2026, 11, 1), collector=collect)
    assert first["revision"] == again["revision"] and len(calls) == 1
    assert first["checks"]["transfers"] == "exception"
    doc = evidence() | {
        "prime": "grove",
        "cutoff": "2026-11-01",
        "capture_hash": digest(raw),
        "source_revision": "source",
        "policy_version": "policy",
    }
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(doc))
    worker.import_evidence(path)
    second = worker.run_day("grove", date(2026, 11, 1), collector=collect)
    assert second["revision"] != first["revision"] and len(calls) == 1
    assert second["checks"]["bookings"] == "pass"

    def fail(*args):
        raise ValueError("secret upstream URL")

    with pytest.raises(ValueError):
        worker.run_day("grove", date(2026, 11, 1), collector=fail, refresh_capture=True)
    with psycopg.connect(database) as conn:
        assert store.read(conn, "grove", date(2026, 11, 1))["revision"] == second["revision"]
        assert store.read(conn, "spark", date(2026, 11, 1), second["revision"]) is None
    monkeypatch.setattr(revenue, "today", lambda: date(2026, 12, 1))
    with ConnectionPool(database, min_size=1, max_size=2) as pool:
        client = TestClient(create_app(PostgresReader(pool, {}, [], 0)))
        result = client.get("/v1/monitoring/grove/at/2026-11-01?section=bookings").json()
        assert result["status"] == "pass" and result["latest_attempt"]["status"] == "failed"
        assert "secret" not in json.dumps(result)
        old = client.get(
            "/v1/monitoring/grove/at/2026-11-01?section=bookings&revision=" + first["revision"]
        ).json()
        assert old["status"] == "unavailable"


def test_old_collector_capture_is_refreshed(database, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.setattr(worker, "configuration", lambda p: ({}, "config"))
    monkeypatch.setattr(worker.revenue_store, "read", lambda *a, **k: None)
    raw = capture() | {
        "collector_version": "old",
        "configuration_hash": "config",
        "pins": {},
        "errors": [],
        "scope": "test",
    }
    calls = []

    def collect(*args):
        calls.append(args)
        return raw.copy()

    worker.run_day("grove", date(2026, 11, 1), collector=collect)
    raw["collector_version"] = worker.COLLECTOR_VERSION
    worker.run_day("grove", date(2026, 11, 1), collector=collect)
    worker.run_day("grove", date(2026, 11, 1), collector=collect)
    assert len(calls) == 2
