from decimal import localcontext

from scripts import dec_spark as replay
from scripts import stage_sheet_december_decisions as st


def test_spark_replay_reproduces_reviewed_statements():
    root = st.approved.ROOT

    def load(release):
        return {
            r["view"]: st.approved.validate_statement(
                (root / "statements" / (r["revision"] + ".json")).read_bytes(), r
            )
            for r in st.approved.release_manifest(root, release)["statements"]
            if r["prime"] == "spark"
        }

    docs = load(replay.BASE)
    with localcontext() as ctx:
        ctx.prec = 100
        replay.amend(docs)
    for doc in docs.values():
        st.statement_layout.rehash(doc)
    assert docs == load("e3f64efef92452b30018c7947fa9ed3c317687f695a7fde5ce56fb1d21380b59")


def test_escrow_and_cash_control():
    import json
    from decimal import Decimal
    from pathlib import Path


    escrow = "0x49506c3aa028693458d6ee816b2ec28522946872"
    alm = "0x1601843c5e9bc251a3272907010afa41fa18347e"
    legs = json.loads(Path(replay.__file__).with_name("dec_escrow.json").read_text())
    assert len({(x["tx"], x["index"]) for x in legs}) == len(legs)
    assert sorted(
        x["units"]
        for x in legs
        if x["sender"] == escrow and x["recipient"] != alm and x["units"] > 10**6
    ) == [17202830000, 116296890000]
    assert (
        sum(x["units"] for x in legs if x["sender"] == alm and x["recipient"] == escrow)
        == 133500000000
    )
    assert dict(replay.weth_yield())["2026-11"] == Decimal("47494.35")
