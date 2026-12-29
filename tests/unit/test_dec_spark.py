from decimal import localcontext

from scripts import dec_spark as replay
from scripts import stage_sheet_december_decisions as st


RELEASE = "a9ce80327ea278e09ca4961b496731302b9d306a22445d7ebb3bd957ab817827"


def load(release):
    root = st.approved.ROOT
    return {
        r["view"]: st.approved.validate_statement(
            (root / "statements" / (r["revision"] + ".json")).read_bytes(), r
        )
        for r in st.approved.release_manifest(root, release)["statements"]
        if r["prime"] == "spark"
    }


def test_spark_replay_reproduces_reviewed_statements():
    docs = load(replay.BASE)
    with localcontext() as ctx:
        ctx.prec = 100
        replay.amend(docs)
    for doc in docs.values():
        st.statement_layout.rehash(doc)
    assert docs == load(RELEASE)


def test_grove_share_sits_in_other_payables_as_on_the_sheet():
    from decimal import Decimal

    lines = st.by_id(load(RELEASE)["balance-sheet"])

    def jan(key):
        cell = lines[key]["values"]["2026-01"]
        return Decimal(cell["value"] if cell["value"] is not None else cell["known_value"])

    # accounting-reference 3f86bfc5, Spark balance sheet, 31 Jan 2026 (D-255, D-212).
    assert lines["payables"]["label"] == "Expenses accrued, not yet paid"
    assert round(jan("payables"), 2) == Decimal("935781.21")
    assert jan("reward_advances") == jan("other_payables.grove_share") == Decimal("78394")
    assert lines["other_payables.grove_share"]["parent"] == "reward_advances"
    assert {"id": "other_payables.grove_share", "sign": 1} in lines["reward_advances"]["components"]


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


def test_bridge_cash_excludes_susds_and_preserves_archived_closes():
    from copy import deepcopy
    from decimal import Decimal as D

    import pytest

    closes = dict(replay.bridge_closes(replay.OBS))
    assert len(closes) == 11
    assert closes["2026-03"] == D("557246.25")
    assert closes["2026-09"] == D("603659.65")
    assert closes["2026-10"] == D("51033.24")
    assert closes["2026-11"] == D("311257.91")
    bad = deepcopy(replay.OBS)
    bad["bridge"]["2026-11"]["sUSDS"] = "100"
    with pytest.raises(ValueError, match="scope"):
        dict(replay.bridge_closes(bad))


def test_morpho_claim_row_has_the_sheet_label():
    income = load(RELEASE)["income"]
    label = "MORPHO claimed by the ALM Proxies"  # accounting-reference 3f86bfc5, income statement
    assert st.by_id(income)["rewards.base_morpho"]["label"] == label
    (row,) = [r for r in income["statement_rows"] if r["id"] == "rewards.base_morpho"]
    assert row["label"] == label


def test_susds_transit_row_has_the_sheet_label():
    income = load(RELEASE)["income"]
    # accounting-reference 3f86bfc5, Spark income statement, row L7.sUSDS.TRANSIT.
    label = "sUSDS in transit between ALM Proxies"
    assert st.by_id(income)["investment.susds.transit"]["label"] == label
    (row,) = [r for r in income["statement_rows"] if r["id"] == "investment.susds.transit"]
    assert row["label"] == label


def test_anchorage_row_has_the_sheet_label():
    income = load(RELEASE)["income"]
    # accounting-reference 3f86bfc5, Spark income statement, row L7.Anchorage.S23.
    (row,) = [r for r in income["statement_rows"] if r["id"] == "allocation.anchorage"]
    assert row["label"] == "Anchorage"
    assert row["metric_id"] == "investment.anchorage"


def test_issuer_reward_rows_follow_the_sheet():
    from decimal import Decimal

    income = load(RELEASE)["income"]
    lines = st.by_id(income)
    rows = {r["id"]: r for r in income["statement_rows"]}

    def nov(key):
        cell = lines[key]["values"]["2026-11"]
        return Decimal(cell["value"] if cell["value"] is not None else cell["known_value"])

    # accounting-reference 3f86bfc5, Spark income statement, Allocation revenue, November 2026:
    # RLUSD (L7.RLUSD.S64) 2,346,422.78 and PYUSD (L7.PYUSD.S28) 1,086,825.26, each holding its
    # conversion result; no "Allocation-linked incentives and rewards" group.
    assert rows["rewards.issuer.rlusd"]["metric_id"] == "statement.allocation.rlusd"
    assert rows["rewards.issuer.pyusd"]["metric_id"] == "statement.allocation.pyusd"
    assert round(nov("statement.allocation.rlusd"), 2) == Decimal("2346422.78")
    assert round(nov("statement.allocation.pyusd"), 2) == Decimal("1086825.26")
    parts = nov("rewards.issuer.rlusd") + nov("investment.venue.rlusd_conversion")
    assert abs(nov("statement.allocation.rlusd") - parts) < Decimal("1e-20")
    for gone in ("statement.family.allocation_rewards", "investment.venue.rlusd_conversion",
                 "investment.venue.pyusd_conversion"):
        assert gone not in rows
    # Allocation revenue keeps its components: the new lines are display rows only.
    assert {"statement.allocation.rlusd", "statement.allocation.pyusd"}.isdisjoint(
        c["id"] for c in lines["statement.interest"]["components"])


def test_incentives_and_launch_liquidity_sit_outside_expenses_booked_and_paid():
    from decimal import Decimal

    cash = st.by_id(load(RELEASE)["cash-flow"])

    def at(key, month):
        cell = cash[key]["values"][month]
        return round(Decimal(cell["value"] if cell["value"] is not None else cell["known_value"]), 2)

    # accounting-reference 3f86bfc5, Spark cash flow, Change in payables: Expenses booked (tab row 17)
    # and Expenses paid (tab row 18).
    sheet = {
        "2026-04": ("1421410.00", "-1164160.63"),
        "2026-06": ("1003097.00", "-979732.11"),
        "2026-07": ("1275282.00", "-2365201.75"),
        "2026-11": ("928282.00", "-738889.72"),
    }
    for month, (booked, paid) in sheet.items():
        assert at("expenses-booked", month) == Decimal(booked)
        assert at("expenses-paid", month) == Decimal(paid)
    assert at("expenses-booked", "2026-08") == Decimal("1275282.00")


def test_sky_direct_legs_are_netted_in_usds_drawn():
    from decimal import Decimal

    cash = st.by_id(load(RELEASE)["cash-flow"])

    def at(key, month):
        cell = cash[key]["values"][month]
        return round(Decimal(cell["value"] if cell["value"] is not None else cell["known_value"]), 2)

    # accounting-reference 3f86bfc5, Spark cash flow: Net change in allocations (row 21) and Net change
    # in USDS drawn (row 26), with Spark's own Sky-direct legs in row 26 (D-043, D-172). July to
    # September is PSM3 USDC on Arbitrum; November also the Uniswap USDT leg.
    sheet = {
        "2026-01": ("-65224539.56", "202335447.42"),
        "2026-07": ("1087549982.19", "-1124508434.18"),
        "2026-08": ("-524139437.66", "529245063.56"),
        "2026-09": ("-849227620.70", "818996511.10"),
        "2026-11": ("1502478849.18", "-1298722854.80"),
    }
    for month, (allocations, drawn) in sheet.items():
        assert at("allocation-changes", month) == Decimal(allocations)
        assert at("usds-drawn", month) == Decimal(drawn)
        assert at("sky-direct-deployments", month) == 0
    # The legs come from the Sheet's own venue lines; the Curve USDT swapped for sUSDS stays an allocation.
    assert round(replay.sky_direct_legs(replay.DATA["spark_cash"]["2026-09"]), 2) == Decimal("82601722.09")
    assert round(replay.sky_direct_legs(replay.DATA["spark_cash"]["2026-01"]), 2) == Decimal("-32485200.96")
