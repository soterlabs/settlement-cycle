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
    for kind in ("income", "balance", "cash_flow"):
        sheet = parse.load_sheet(kind)
        assert len(sheet.months) == 85
        assert sheet.months[0][1] == "2019-11"
        assert sheet.months[-1][1] == "2026-11"


def test_estimate_marking():
    # The 22 Dec 2026 workbook marks estimates with the legend's light-red
    # fill; red font is the earlier marking, kept on the token-price memos.
    assert parse.Cell(row=1, col=3, coord="C1", fill_color=parse.ESTIMATE_FILL).is_estimate
    assert parse.Cell(row=1, col=3, coord="C1", font_color=parse.ESTIMATE_FONT).is_estimate
    assert not parse.Cell(row=1, col=3, coord="C1", fill_color="FFEDEDED", font_color="FF595959").is_estimate


def test_taxonomy_totals_and_controls():
    tax = taxonomy.build(parse.load_sheet("income"))
    total = next(ln for ln in tax.lines if ln.id == "income.total_net_revenue")
    assert total.kind == "total"
    assert total.components == ["income.net_operating_revenue", "income.net_operating_revenue.other_income"]
    net = next(ln for ln in tax.lines if ln.id == "income.net_income")
    assert net.kind == "total"
    assert net.components == ["income.total_net_revenue", "income.total_expenses"]
    assert not tax.duplicate_ids
    # Primes layout convention: sections and d0 rollups never parent their
    # rows; detail subtotals keep parenting their leaves.
    by = {ln.id: ln for ln in tax.lines}
    assert by["income.net_interest_income.liquidation_revenue"].parent is None
    assert by["income.revenue.interest_income"].parent is None
    assert (
        by["income.revenue.interest_income.crypto_vaults"].parent
        == "income.revenue.interest_income"
    )
    # SC-083: the adjusted block below Net income is its own section; its
    # rows roll up from the statement's own lines.
    assert by["income.adjusted_excludes_sky_expenses"].kind == "section"
    assert by["income.adjusted_net_income"].components == ["income.total_net_revenue", "income.adjusted_expenses"]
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
    assert all(len(docs[k]) == 85 for k in ("income", "balance", "cash_flow"))
    inc = docs["income"]["2019-11"]
    assert inc["schema_version"] == "sky-core-month.v1"
    assert inc["source"]["workbook_sha256"].startswith("c705818b")
    ni = next(r for r in inc["rows"] if r["id"] == "income.net_income")
    assert ni["metric"]["value"] == "46564.38"

    # November's settlement posts are in (SC-024): no TBD cell anywhere.
    unavailable = [
        (k, m, r["id"])
        for k in docs
        for m, doc in docs[k].items()
        for r in doc["rows"]
        if r.get("metric") and r["metric"]["status"] == "unavailable"
    ]
    assert unavailable == []

    # Workbook estimates plus the reference correction for BX16.
    estimates = {
        k: sum(
            1
            for doc in docs[k].values()
            for r in doc["rows"]
            if r.get("metric") and r["metric"]["quality"] == "estimate" and r["metric"]["status"] == "available"
        )
        for k in docs
    }
    assert estimates == {"income": 90, "balance": 40, "cash_flow": 22}
    assert all(r["metric"]["quality"] == "supported" for r in docs["income"]["2019-11"]["rows"] if r.get("metric"))

    # Bridge: every nonzero recomputation stays within the documented bound.
    bridges = [
        abs(Decimal(r["metric"]["bridge"]))
        for doc in docs["balance"].values()
        for r in doc["rows"]
        if r.get("metric") and r["metric"].get("bridge")
    ]
    assert bridges and max(bridges) <= BRIDGE_LIMIT
    assert max(bridges) == Decimal("1.08")

    # Income recomputes exactly. Cash flow uses rounded balance sheet inputs.
    for k in ("income", "cash_flow"):
        differences = [
            Decimal(r["metric"]["bridge"]) for doc in docs[k].values() for r in doc["rows"]
            if r.get("metric") and r["metric"].get("bridge")
        ]
        if k == "income":
            assert not differences
        else:
            assert len(differences) == 34
            assert max(differences) == Decimal("0.08")


def test_evaluate_leading_minus():
    # SC-083's "Less: SKY expenses" rows are =-<row>: a leading minus
    # negates the first term (it was dropped before, a sign flip).
    grid = importer._Grid(parse.load_sheet("income"))
    col = 78  # BZ
    assert importer.evaluate("=-BZ124", col, grid, None) == -grid.value(124, col)
    assert importer.evaluate("=-BZ124+BZ123", col, grid, None) == grid.value(123, col) - grid.value(124, col)


def test_cash_flow_taxonomy():
    tax = taxonomy.build(parse.load_sheet("cash_flow"))
    by = {ln.id: ln for ln in tax.lines}
    assert not tax.duplicate_ids
    assert by["cashflow.net_cash_from_operating_activities"].components == [
        "cashflow.operating_activities.net_income",
        "cashflow.operating_activities.adjustments_for_non_cash_items",
        "cashflow.operating_activities.change_in_receivables",
        "cashflow.operating_activities.change_in_payables",
    ]
    # Net income comes from the income statement's own row.
    ni = by["cashflow.operating_activities.net_income"]
    assert ni.kind == "leaf" and ni.external_refs[0]["sheet"] == "Income Statement - Sky Core"
    # A formula reading another sheet as well as rows 7 and 28 is a derived
    # leaf, not a subtotal of those rows.
    derived = by["cashflow.operating_activities.adjustments_for_non_cash_items.non_stable_assets_received_spent"]
    assert derived.kind == "leaf" and derived.components == []
    # The whole Check 1 block is control, sub-headings included.
    assert [ln.row_index for ln in tax.lines if ln.region == "control"] == [46, 47, 48, 49, 50, 52, 53, 54, 56, 57]
    assert len([ln for ln in tax.lines if ln.kind == "control"]) == 7
    # The "What counts as cash" text table is not a statement line.
    assert max(ln.row_index for ln in tax.lines) == 57


def test_projection_years(rows):
    res = project.annual("income", 2026, date(2026, 12, 10), rows("income", 2026))
    states = {p["key"]: p["state"] for p in res["periods"]}
    assert states["2026-01"] == "complete"
    assert states["2026-11"] == "complete"  # settlement posts in (SC-024)
    assert states["2026-12"] == "future"
    ni = next(x for x in res["lines"] if x["id"] == "income.net_income")
    assert ni["total"]["display"] == "YTD"
    assert ni["total"]["value"] == "94877827.25"
    # A YTD total is as provenanced as its summands: the union of the summed
    # months' cell refs rides along (one workbook cell per month).
    assert len(ni["total"]["source_refs"]) == 11
    assert ni["total"]["source_refs"][0] == "sky-core:Income Statement - Sky Core:BY142"  # 2026-01, col 77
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
    assert ta["total"]["value"] == "7684517999"
    assert ta["total"]["source_refs"] == ta["values"]["2026-11"]["source_refs"]
    assert len(bres["memos"]) > 0
    nov = next(c for c in bres["controls"] if c["month"] == "2026-11")
    assert nov["gap"] == "-742"
    assert nov["status"] == "good"  # recomputed from the imported totals, never the cached cells
    assert nov["workbook"].get("balance.control.status_1_or_less_good_1_to_3_okay_3_or_more_bad") == "good"
    # Workbook cells are raw text: blank cells are omitted, never null.
    assert None not in nov["workbook"].values()
    dec = next(c for c in bres["controls"] if c["month"] == "2026-12")
    assert dec["state"] == "future" and "gap" not in dec
    assert "workbook" not in dec  # months without a document carry no control fields at all


def test_projection_partial_month(rows):
    # No TBD cell is left in the workbook; a month with one unavailable line
    # still projects as partial with a known-value YTD.
    import copy

    year = copy.deepcopy(rows("income", 2026))
    nov = next(r for r in year if r["month"] == "2026-11")
    line = next(r for r in nov["document"]["rows"] if r["id"].endswith(".litepsm"))
    line["metric"] = {**line["metric"], "value": None, "status": "unavailable", "reason": "awaiting_settlement_post"}
    nov["document_hash"] = digest(nov["document"])
    res = project.annual("income", 2026, date(2026, 12, 10), year)
    assert {p["key"]: p["state"] for p in res["periods"]}["2026-11"] == "partial"
    litepsm = next(x for x in res["lines"] if x["id"] == line["id"])
    assert litepsm["values"]["2026-11"]["reason"] == "awaiting_settlement_post"
    assert litepsm["total"]["value"] is None and litepsm["total"]["known_value"]


def test_cash_flow_projection(rows):
    res = project.annual("cash_flow", 2026, date(2026, 12, 10), rows("cash_flow", 2026))
    assert res["statement"] == "cash-flow"
    by = {x["id"]: x for x in res["lines"]}
    net = by["cashflow.net_increase_decrease_in_capital_and_stablecoin_balances"]
    assert net["values"]["2026-11"]["value"] == "44454866.91"
    assert net["total"]["display"] == "YTD" and net["total"]["value"] == "93466290.49"
    # Net income on the cash flow is the income statement's, month by month.
    ires = project.annual("income", 2026, date(2026, 12, 10), rows("income", 2026))
    ini = next(x for x in ires["lines"] if x["id"] == "income.net_income")
    cni = by["cashflow.operating_activities.net_income"]
    assert all(cni["values"][m]["value"] == ini["values"][m]["value"] for m in cni["values"])
    # SC-054: Calteram principal repaid 30 Nov 2026.
    assert by[
        "cashflow.investing_activities.purchases_of_proceeds_from_investments.loan_to_calteram"
    ]["values"]["2026-11"]["value"] == "31799987.93"
    assert "memos" not in res
    # Check 1 recomputed: the four balances' change less the statement's net increase.
    nov = next(c for c in res["controls"] if c["month"] == "2026-11")
    assert nov["gap"] == "99.09" and nov["status"] == "good"
    assert nov["workbook"]["cashflow.control.gap_balances_minus_statement"] == "99"
    assert all(c.get("status") == "good" for c in res["controls"] if c["state"] == "complete")
    dec = next(c for c in res["controls"] if c["month"] == "2026-12")
    assert dec == {"month": "2026-12", "state": "future"}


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
    reader = _Reader(rows("income", 2026) + rows("balance", 2026) + rows("cash_flow", 2026))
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
    assert cf.status_code == 200
    assert cf.json()["statement"] == "cash-flow"
    assert "controls" in cf.json() and "memos" not in cf.json()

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
    assert closed
    conn.commit.assert_called_once()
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


def test_cash_flow_checks_both_source_sheets():
    from dataclasses import replace

    for kind, row in (("balance", 4), ("income", 142)):
        sheets = {key: parse.load_sheet(key) for key in ("income", "balance", "cash_flow")}
        source = sheets[kind]
        cell = source.cell(row, 87)
        target = next(r for r in source.rows if r.index == row)
        target.cells[87] = replace(cell, value=cell.value + 100)
        with pytest.raises(ValueError, match=r"cash_flow 2026-11.*drifts"):
            importer.import_statement(sheets, "cash_flow", "2026-11")


def test_atomic_release_and_failure(monkeypatch, docs):
    from unittest.mock import MagicMock

    from settle.revenue.sky_core import job, store
    from settle.store import db

    conn = MagicMock()
    monkeypatch.setattr(db, "connect", lambda: conn)
    conn.__enter__.return_value = conn
    publish = MagicMock(return_value="abc")
    monkeypatch.setattr(store, "publish", publish)
    monkeypatch.setattr(job, "import_statement", lambda sheets, k, m: docs[k][m])
    assert job.run() == 0
    assert publish.call_count == 255
    conn.commit.assert_called_once()
    conn.reset_mock()
    publish.reset_mock()

    def fail_last(sheets, k, m):
        if (k, m) == ("cash_flow", "2026-11"):
            raise ValueError("invalid final month")
        return docs[k][m]

    monkeypatch.setattr(job, "import_statement", fail_last)
    assert job.run() == 1
    publish.assert_not_called()
    conn.execute.return_value.fetchall.return_value = [("balance", "2026-01", "stale")]
    with pytest.raises(ValueError, match="entire workbook"):
        job._check_retained(conn, {("balance", "2026-01"): {}}, {})
