from decimal import localcontext

from scripts import dec_grove as replay
from scripts import stage_sheet_december_decisions as st


def test_grove_replay_reproduces_reviewed_statements():
    root = st.approved.ROOT

    def load(release):
        return {
            r["view"]: st.approved.validate_statement(
                (root / "statements" / (r["revision"] + ".json")).read_bytes(), r
            )
            for r in st.approved.release_manifest(root, release)["statements"]
            if r["prime"] == "grove"
        }

    docs = load(replay.BASE)
    with localcontext() as ctx:
        ctx.prec = 100
        replay.amend(docs)
    for doc in docs.values():
        st.statement_layout.rehash(doc)
    assert docs == load("e8bb66e09e731d1b72f304e541b4e217a6cccf37b62723093092ad375ffdfcd6")
