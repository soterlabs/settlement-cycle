from decimal import Decimal as D

from scripts.dec_entity_control import ROOT, run
from scripts.dec_osero import calculate


def test_local_osero_reconciliation(tmp_path):
    result = run("osero", calculate, tmp_path)
    assert len(result) == 5
    assert (tmp_path / "dec_osero_checks.csv").read_bytes() == (
        ROOT / "dec_osero_checks.csv"
    ).read_bytes()
    for r in result:
        assert abs(r["local BS"]) < D("3")
        assert abs(r["local CF"]) < D("3")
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
        if r["prime"] == "osero"
    }


def test_osero_replay_reproduces_reviewed_statements(tmp_path):
    from decimal import localcontext

    from scripts import stage_sheet_december_decisions as st
    from scripts.dec_osero import details, prepare
    from scripts.dec_release import entity_amend

    amend, data = entity_amend("osero", calculate, details, prepare=prepare, output=tmp_path)
    docs = load(data["release"])
    with localcontext() as ctx:
        ctx.prec = 100
        amend(docs)
    for doc in docs.values():
        st.statement_layout.rehash(doc)
    assert docs == load(RELEASE)


def test_november_prepayment_sits_in_prepaid_expenses_as_on_the_sheet():
    from scripts import stage_sheet_december_decisions as st

    report = load(RELEASE)["balance-sheet"]
    lines = st.by_id(report)
    nov = {k: lines[k]["values"]["2026-11"]["value"] for k in lines}
    # accounting-reference 3f86bfc5, Osero balance sheet, 30 Nov 2026: Other assets > Prepaid
    # expenses 60,976.91 (oa.pre, D-215), and no "Other" row.
    assert lines["reference.balance.oa.pre"]["label"] == "Prepaid expenses"
    assert lines["reference.balance.oa.pre"]["parent"] == "assets.other"
    assert D(nov["reference.balance.oa.pre"]) == D(nov["assets.other"]) == D("60976.91")
    assert D(nov["reference.balance.oa.other"]) == 0
    ids = [line["id"] for line in report["lines"]]
    assert ids.index("reference.balance.oa.pre") == ids.index("assets.other") + 1


def test_reclassified_funding_sits_in_other_contributions_as_on_the_sheet():
    from scripts import stage_sheet_december_decisions as st

    lines = st.by_id(load(RELEASE)["balance-sheet"])

    def at(key, month):
        return D(lines[key]["values"][month]["value"])

    # accounting-reference 3f86bfc5, Osero balance sheet: Contributed capital > Other
    # contributions 217,500 (cc.oth, D-048), and the children add up to their parent.
    for month in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        assert at("equity.offchain", month) == D("217500")
    for month in ("2026-07", "2026-08", "2026-09"):
        children = sum(
            at(k, month)
            for k in ("reference.balance.cc.sky", "reference.balance.cc.inv", "equity.offchain")
        )
        assert children == at("equity.capital", month)
