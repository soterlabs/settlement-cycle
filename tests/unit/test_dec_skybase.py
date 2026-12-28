from decimal import Decimal as D

from scripts.dec_entity_control import ROOT, run
from scripts.dec_skybase import calculate


def test_local_skybase_reconciliation(tmp_path):
    result = run("skybase", calculate, tmp_path)
    assert len(result) == 11
    assert (tmp_path / "dec_skybase_checks.csv").read_bytes() == (
        ROOT / "dec_skybase_checks.csv"
    ).read_bytes()
    for r in result:
        assert abs(r["local BS"]) < D("2")
        assert abs(r["local CF"]) < D("2")
        assert abs(
            r["cash change"] - r["operating cash"] - r["investing cash"] - r["financing cash"]
        ) < D(".01")


RELEASE = "cde7b241d8c7f73aa94c4562017da1e6528b6f9e63d97397c897a466c12d5f09"


def load(release):
    from scripts import stage_sheet_december_decisions as st

    root = st.approved.ROOT
    return {
        r["view"]: st.approved.validate_statement(
            (root / "statements" / (r["revision"] + ".json")).read_bytes(), r
        )
        for r in st.approved.release_manifest(root, release)["statements"]
        if r["prime"] == "skybase"
    }


def test_skybase_replay_reproduces_reviewed_statements(tmp_path):
    from decimal import localcontext

    from scripts import stage_sheet_december_decisions as st
    from scripts.dec_release import entity_amend
    from scripts.dec_skybase import details, other_income

    amend, data = entity_amend("skybase", calculate, details, other_income, output=tmp_path)
    docs = load(data["release"])
    with localcontext() as ctx:
        ctx.prec = 100
        amend(docs)
    for doc in docs.values():
        st.statement_layout.rehash(doc)
    assert docs == load(RELEASE)


def test_november_pendle_purchase_sits_in_pendle_positions():
    import json

    from scripts import stage_sheet_december_decisions as st

    lines = st.by_id(load(RELEASE)["balance-sheet"])
    def nov(key):
        cell = lines[key]["values"]["2026-11"]
        return D(cell["value"] if cell["value"] is not None else cell["known_value"])

    pendle = json.loads((ROOT / "dec_skybase_evidence.json").read_text(), parse_float=D)["closing"]
    # accounting-reference 3f86bfc5, Skybase balance sheet, 30 Nov 2026: Pendle sUSDS positions
    # 1,009,908.15 (oa.pendle). The PENDLE tokens (1,081.62) are still in this row; the Sheet shows
    # them under Non-stable assets, which Skybase's balance sheet does not have.
    assert round(nov("assets.treasury") - D(str(pendle["value_usd"])), 2) == D("1009908.15")
    # Prepaid expenses: 281,378.03 on the Sheet; the 1.17 difference predates the purchase.
    assert round(nov("assets.prepaid_expenses"), 2) == D("281379.20")
