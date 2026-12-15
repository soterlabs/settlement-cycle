"""Approved dashboard reads must stay independent of the worker's latest pointer."""

import gzip
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from settle.api.app import create_app
from settle.revenue import approved_dashboard as approved

ROOT = Path(__file__).resolve().parents[2] / "reporting-publications"
PATH = "/v3/reporting/dashboard/spark/2026/income"
RELEASE_COMMIT = "a" * 40


@pytest.fixture(scope="module")
def released():
    pointer, unresolved = approved.release_pointer(ROOT)
    revisions = dict(pointer["commits"])
    revisions.update({key: key[:40] for key in unresolved})
    revisions[pointer["release"]] = RELEASE_COMMIT
    return approved.ApprovedDashboard(ROOT, revisions)


def test_approved_reads_and_fallback_stay_frozen(monkeypatch, released):
    async def verify(*_):
        return released

    monkeypatch.setenv("SETTLE_APPROVED_DASHBOARD", "1")
    monkeypatch.setattr(approved, "from_deployed_commit", verify)
    reader = Mock()
    row = released.latest["spark", "income"]
    legacy_body = gzip.decompress(row["body_gzip"]) + b"\n"
    legacy_revision = approved.sha256(legacy_body)
    reader.dashboard_publication.return_value = {
        **row,
        "revision": legacy_revision,
        "body_gzip": gzip.compress(legacy_body),
        "published_at": datetime.fromisoformat("2026-12-31T12:00:00+00:00"),
    }
    with TestClient(create_app(reader)) as client:
        metadata = client.get(PATH + "/latest").json()
        assert metadata["release_revision"] == RELEASE_COMMIT
        assert metadata["revision"] == row["revision"]
        via_commit = client.get(f"{PATH}/{RELEASE_COMMIT}")
        via_digest = client.get(
            f"{PATH}/{metadata['revision']}", headers={"Accept-Encoding": "identity"}
        )
        assert via_commit.status_code == via_digest.status_code == 200
        assert via_commit.content == via_digest.content
        assert approved.sha256(via_digest.content) == metadata["revision"]
        assert (
            client.get(
                f"{PATH}/{RELEASE_COMMIT}", headers={"If-None-Match": via_commit.headers["etag"]}
            ).status_code
            == 304
        )
        for year in ("2026", "02026"):
            response = client.get(f"/v3/reporting/statements?prime=spark&year={year}")
            assert response.json() == via_digest.json()["report"]
        assert (
            client.get(
                "/v3/reporting/statements?prime=spark&year=2026&cutoff=2026-12-10"
            ).status_code
            == 404
        )
        assert client.get("/v3/reporting/margins?prime=grove&year=2026").status_code == 404
        assert client.get("/v3/reporting/expenses?prime=spark&year=2026").status_code == 404
        assert client.get(f"{PATH}/{'c' * 40}").status_code == 404
        reader.dashboard_publication.assert_not_called()
        assert client.get(f"{PATH}/{legacy_revision}").status_code == 404
        reader.dashboard_publication.return_value["published_at"] = datetime.fromisoformat(
            "2026-12-09T12:00:00+00:00"
        )
        assert client.get(f"{PATH}/{legacy_revision}").status_code == 200
        reader.dashboard_publication.return_value["body_gzip"] = row["body_gzip"]
        assert client.get(f"{PATH}/{legacy_revision}").status_code == 404


def test_candidate_reader_is_independent_of_serving_config(monkeypatch):
    monkeypatch.setenv("SETTLE_APPROVED_DASHBOARD", "1")
    reader = Mock()
    reader.dashboard_publication.return_value = dict(
        revision="a" * 64,
        as_of="2026-12-10",
        published_at="2026-12-10T00:00:00+00:00",
    )
    with TestClient(create_app(reader, candidate_reader=True)) as client:
        assert client.get(PATH + "/latest").json()["revision"] == "a" * 64


def test_retain_scopes_reuses_previous_approved_statement_bytes():
    from scripts.approved_dashboard_release import retained_statements

    scope = {("grove", "income")}
    [(meta, body)] = retained_statements(ROOT, scope)
    assert (meta["prime"], meta["view"]) == ("grove", "income")
    assert approved.sha256(body) == meta["revision"]
    approved.validate_statement(body, meta)
    with pytest.raises(ValueError, match="Unknown statement scope"):
        list(retained_statements(ROOT, {("grove", "unknown")}))


def test_grove_net_income_memo_preserves_direct_cash_flows(released):
    from scripts.approved_dashboard_release import grove_cash_with_approved_income

    def entry(view):
        meta = released.latest["grove", view]
        return meta, gzip.decompress(meta["body_gzip"])

    cash, income = entry("cash-flow"), entry("income")
    before = approved.validate_statement(cash[1], cash[0])
    source = approved.validate_statement(income[1], income[0])
    row, body = grove_cash_with_approved_income(cash, income)
    after = approved.validate_statement(body, row)
    lines = {line["id"]: line for line in after["lines"]}
    memo = lines.pop("net-income")
    net_income = next(line for line in source["lines"] if line["id"] == "statement.net_income")
    assert memo["values"]["2026-09"]["value"] == net_income["values"]["2026-09"]["value"]
    assert income[0]["revision"] in memo["values"]["2026-09"]["source_paths"]
    assert memo["values"]["2026-12"]["applicability"] == "not_applicable"
    assert lines == {line["id"]: line for line in before["lines"] if line["id"] != "net-income"}


def test_spark_equity_uses_approved_cash_months(released):
    from decimal import Decimal, localcontext

    from settle.revenue.cash_flow.model import amount

    def report(view):
        meta = released.latest["spark", view]
        return approved.validate_statement(gzip.decompress(meta["body_gzip"]), meta)

    balance = report("balance-sheet")
    cash = report("cash-flow")
    income = next(line for line in cash["lines"] if line["id"] == "net-income")
    earnings = next(line for line in balance["lines"] if line["id"] == "current_earnings")
    with localcontext() as context:
        context.prec = 100
        cumulative = Decimal(0)
        for period, flow in zip(balance["periods"], cash["periods"], strict=True):
            month = period["key"]
            assert month == flow["key"]
            if not flow["revision"] or period["actual_cutoff"] != flow["actual_cutoff"]:
                break
            assert period["sources"]["cash"] == "cash:" + flow["revision"], month
            value = amount(income["values"][month])
            if value is None:
                break
            cumulative += value
            assert amount(earnings["values"][month]) == cumulative, month
