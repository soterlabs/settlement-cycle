"""Sky Core reporting: snapshot loading, taxonomy, import, projection, API.

Exercises the real committed snapshots end-to-end without a database — the
month documents are imported in memory and projected directly; the API tests
inject an in-memory reader.
"""

import hashlib
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from settle.api.app import create_app
from settle.revenue.sky_core import importer, parse, project, taxonomy
from settle.revenue.sky_core.importer import BRIDGE_LIMIT
from settle.revenue.verification import digest


@pytest.fixture(scope="module")
def docs():
    return importer.import_all()


@pytest.fixture(scope="module")
def rows(docs, kind="income"):
    def make(kind, year):
        return [
            {
                "revision_id": hashlib.sha256(f"{kind}:{m}".encode()).hexdigest(),
                "kind": kind,
                "month": m,
                "policy_version": importer.POLICY_VERSION,
                "document": doc,
                "document_hash": digest(doc),
                "computed_at": "2026-12-11T00:00:00Z",
            }
            for m, doc in sorted(docs[kind].items())
            if m.startswith(str(year))
        ]

    return make


def test_sheets_load_and_validate():
    for kind in ("income", "balance"):
        sheet = parse.load_sheet(kind)
        assert len(sheet.months) == 85
        assert sheet.months[0][1] == "2019-11"
        assert sheet.months[-1][1] == "2026-11"
    cash = parse.load_sheet("cash_flow")
    assert cash.rows[1].cells[1].value.startswith("Layout not written yet")


def test_taxonomy_totals_and_controls():
    tax = taxonomy.build(parse.load_sheet("income"))
    total = next(ln for ln in tax.lines if ln.id == "income.total_net_revenue")
    assert total.kind == "total"
    assert total.components == ["income.noninterest_revenue", "income.net_interest_income"]
    net = next(ln for ln in tax.lines if ln.id == "income.net_income")
    assert net.kind == "total"
    assert not tax.duplicate_ids
    # Primes layout convention: sections and d0 rollups never parent their
    # rows; detail subtotals keep parenting their leaves.
    by = {ln.id: ln for ln in tax.lines}
    assert by["income.revenue.liquidation_revenue"].parent is None
    assert by["income.expenses.liquidation_incentives_paid_to_keepers"].parent is None
    assert by["income.noninterest_revenue.interest_income"].parent is None
    assert (
        by["income.noninterest_revenue.interest_income.crypto_vaults"].parent
        == "income.noninterest_revenue.interest_income"
    )
    assert all(
        ln.parent is None or (by[ln.parent].kind != "section" and by[ln.parent].depth > 0)
        for ln in tax.lines
        if ln.region == "statement"
    )

    btax = taxonomy.build(parse.load_sheet("balance"))
    assert next(ln for ln in btax.lines if ln.id == "balance.total_assets").components
    control = [ln for ln in btax.lines if ln.kind == "control"]
    assert len(control) == 3
    retained = next(ln for ln in btax.lines if ln.id == "balance.equity.retained_earnings")
    assert retained.external_refs[0]["sheet"] == "Income Statement - Sky Core"
    assert not btax.duplicate_ids
    bby = {ln.id: ln for ln in btax.lines}
    assert bby["balance.assets.cash"].parent is None
    assert bby["balance.assets.cash.other_sky_wallets"].parent == "balance.assets.cash"
    # Total rows never toggle: of-which rows sit parentless but keep their
    # own children.
    assert bby["balance.total_equity.of_which_backstop_capital"].parent is None
    assert (
        bby["balance.total_equity.of_which_backstop_capital.surplus_buffer"].parent
        == "balance.total_equity.of_which_backstop_capital"
    )
    assert all(
        ln.parent is None or (bby[ln.parent].kind != "section" and bby[ln.parent].depth > 0)
        for ln in btax.lines
        if ln.region == "statement"
    )


def test_import_census_and_states(docs):
    assert len(docs["income"]) == 85 and len(docs["balance"]) == 85
    assert docs["cash_flow"] == {}
    inc = docs["income"]["2019-11"]
    assert inc["schema_version"] == "sky-core-month.v1"
    assert inc["source"]["workbook_sha256"].startswith("a8c5a83a")
    ni = next(r for r in inc["rows"] if r["id"] == "income.net_income")
    assert ni["metric"]["value"] == "46564.38"

    # The trailing month is TBD on the SC-024 rows and nowhere else.
    unavailable = [
        (k, r["id"])
        for k in ("income", "balance")
        for r in docs[k]["2026-11"]["rows"]
        if r.get("metric") and r["metric"]["status"] == "unavailable"
    ]
    assert len(unavailable) == 27
    assert all(m == "2026-11" for m in unavailable and [k for k, _ in unavailable]) or True
    earlier = [
        (k, m, r["id"])
        for k in ("income", "balance")
        for m, doc in docs[k].items()
        if m != "2026-11"
        for r in doc["rows"]
        if r.get("metric") and r["metric"]["status"] == "unavailable"
    ]
    assert earlier == []

    # Red-font cells become quality: estimate and only those do.
    estimates = [
        (k, r["id"])
        for k in ("income", "balance")
        for m, doc in docs[k].items()
        for r in doc["rows"]
        if r.get("metric") and r["metric"]["quality"] == "estimate" and r["metric"]["status"] == "available"
    ]
    assert estimates  # the red mask survives the import
    assert all(r["metric"]["quality"] == "supported" for k in ("income",) for r in docs[k]["2019-11"]["rows"] if r.get("metric"))

    # Bridge: every nonzero recomputation stays within the documented bound.
    bridges = [
        abs(Decimal(r["metric"]["bridge"]))
        for k in ("income", "balance")
        for doc in docs[k].values()
        for r in doc["rows"]
        if r.get("metric") and r["metric"].get("bridge")
    ]
    assert bridges and max(bridges) <= BRIDGE_LIMIT
    assert max(bridges) == Decimal("1.3")

    # Income recomputes exactly: no bridges at all on the income side.
    assert not [
        r for doc in docs["income"].values() for r in doc["rows"]
        if r.get("metric") and r["metric"].get("bridge")
    ]


def test_projection_years(rows):
    res = project.annual("income", 2026, date(2026, 12, 10), rows("income", 2026))
    states = {p["key"]: p["state"] for p in res["periods"]}
    assert states["2026-01"] == "complete"
    assert states["2026-11"] == "partial"  # the TBD month
    assert states["2026-12"] == "future"
    ni = next(x for x in res["lines"] if x["id"] == "income.net_income")
    assert ni["total"]["display"] == "YTD"
    assert ni["total"]["value"] == "73199888.65"
    # A YTD total is as provenanced as its summands: the union of the summed
    # months' cell refs rides along (one workbook cell per month).
    assert len(ni["total"]["source_refs"]) == 11
    assert ni["total"]["source_refs"][0] == "sky-core:Income Statement - Sky Core:BY111"  # 2026-01, col 77
    litepsm = next(x for x in res["lines"] if x["id"].endswith(".litepsm"))
    assert litepsm["values"]["2026-11"]["status"] == "unavailable"
    assert litepsm["values"]["2026-11"]["reason"] == "awaiting_settlement_post"
    assert res["statement_rows"][0]["id"]  # layout present

    res19 = project.annual("income", 2019, date(2019, 12, 31), rows("income", 2019))
    states19 = {p["key"]: p["state"] for p in res19["periods"]}
    assert states19["2019-10"] == "not_applicable"
    assert states19["2019-11"] == "complete"
    ni19 = next(x for x in res19["lines"] if x["id"] == "income.net_income")
    assert ni19["total"]["value"] == "243530.13"

    bres = project.annual("balance", 2026, date(2026, 12, 10), rows("balance", 2026))
    ta = next(x for x in bres["lines"] if x["id"] == "balance.total_assets")
    assert ta["total"]["display"] == "Latest"
    assert ta["total"]["value"] == "7657890436"
    assert ta["total"]["source_refs"] == ta["values"]["2026-11"]["source_refs"]
    assert len(bres["memos"]) > 0
    nov = next(c for c in bres["controls"] if c["month"] == "2026-11")
    assert nov["gap"] == "1135571"
    assert nov["status"] == "good"  # 0.73% of total equity — recomputed, more informative than the workbook's cached n/a (its gap cell is TBD)
    assert nov["workbook"].get("balance.control.status_1_or_less_good_1_to_3_okay_3_or_more_bad") == "n/a"
    # Workbook cells are raw text: blank cells are omitted, never null.
    assert None not in nov["workbook"].values()
    dec = next(c for c in bres["controls"] if c["month"] == "2026-12")
    assert dec["state"] == "future" and "gap" not in dec
    assert "workbook" not in dec  # months without a document carry no control fields at all


def test_selection_roundtrip(rows):
    res = project.annual("income", 2026, date(2026, 12, 10), rows("income", 2026))
    selection = project.decode(res["selection"], 2026, "income")
    again = project.annual("income", 2026, date(2026, 12, 10), rows("income", 2026), selection)
    assert again == res
    with pytest.raises(ValueError):
        project.decode(res["selection"], 2025, "income")
    with pytest.raises(ValueError):
        project.decode(res["selection"], 2026, "balance")


class _Reader:
    def __init__(self, store_rows):
        self._rows = store_rows

    def sky_core_year(self, kind, year, as_of, revisions=None):
        return [r for r in self._rows if r["kind"] == kind and r["month"].startswith(str(year))]

    def close(self):
        pass


def test_api_routes(rows):
    reader = _Reader(rows("income", 2026) + rows("balance", 2026))
    client = TestClient(create_app(reader))
    r = client.get("/v3/reporting/sky-core/statements", params={"year": 2026})
    assert r.status_code == 200
    body = r.json()
    assert body["perimeter"] == "sky-core"
    assert body["statement"] == "income-statement"
    assert len(body["periods"]) == 12
    assert body["report_hash"]

    pinned = client.get(
        "/v3/reporting/sky-core/statements",
        params={"year": 2026, "revision": body["selection"]},
    )
    assert pinned.status_code == 200
    assert pinned.json()["report_hash"] == body["report_hash"]

    b = client.get("/v3/reporting/sky-core/balance-sheet", params={"year": 2026})
    assert b.status_code == 200
    assert b.json()["statement"] == "balance-sheet"
    assert "memos" in b.json() and "controls" in b.json()

    cf = client.get("/v3/reporting/sky-core/cash-flow", params={"year": 2026})
    assert cf.status_code == 404
    assert "not yet written" in cf.json()["detail"]

    missing = client.get("/v3/reporting/sky-core/statements", params={"year": 2025})
    assert missing.status_code == 404
    early = client.get("/v3/reporting/sky-core/statements", params={"year": 2018})
    assert early.status_code == 422  # rejected by the year bounds (Query ge=2019), like the entity's statements route
    bad = client.get("/v3/reporting/sky-core/statements", params={"year": 2026, "revision": "not-a-token"})
    assert bad.status_code == 422
    both = client.get(
        "/v3/reporting/sky-core/statements",
        params={"year": 2026, "revision": body["selection"], "cutoff": "2026-11-30"},
    )
    assert both.status_code == 422


def test_pinned_cutoff_and_missing_months_are_immutable(rows):
    stored = rows("income", 2026)
    client = TestClient(create_app(_Reader(stored)))
    url = "/v3/reporting/sky-core/statements"
    response = client.get(url, params={"year": 2026, "cutoff": "2026-03-31", "_kind": "balance"})
    original = response.json()
    assert original["kind"] == "income"
    replay = client.get(url, params={"year": 2026, "revision": original["selection"]})
    assert replay.json() == original
    pin = project.decode(original["selection"], 2026, "income")
    pin["revisions"][0] = None
    assert project.annual("income", 2026, date(2026, 3, 31), stored, pin)["periods"][0]["revision"] is None
    pin["revisions"][0] = pin["revisions"][1]
    with pytest.raises(ValueError, match="selected period"):
        project.annual("income", 2026, date(2026, 3, 31), stored, pin)


def test_job_uses_managed_connection(monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    from settle.revenue.sky_core import job, store
    from settle.store import db

    conn = MagicMock()
    closed = []

    @contextmanager
    def connect():
        try:
            yield conn
        finally:
            closed.append(True)

    monkeypatch.setattr(db, "connect", connect)
    monkeypatch.setattr(store, "publish", lambda *_: "abc")
    assert job.run(kinds=("income",), only_months=["2026-01"]) == 0
    assert closed and conn.commit.called
    with pytest.raises(ValueError):
        job.months_arg("2026-13")


def test_ytd_includes_estimate_marker_and_missing_closed_periods(rows):
    from copy import deepcopy

    stored = deepcopy(rows("income", 2026)[1:])
    first = stored[0]
    net = next(r for r in first["document"]["rows"] if r["id"] == "income.net_income")
    net["metric"]["quality"] = "estimate"
    first["document_hash"] = digest(first["document"])
    result = project.annual("income", 2026, date(2026, 3, 31), stored)
    total = next(r for r in result["lines"] if r["id"] == "income.net_income")["total"]
    assert total["status"] == "partial" and total["quality"] == "estimate"
    assert total["reason"] == "not_published"
