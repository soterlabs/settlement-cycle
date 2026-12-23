"""Native Grove closing balance rows from October 2026 (grove_balance)."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.revenue.entity import grove_balance as gb
from settle.revenue.entity.build import row, subtotal
from settle.revenue.entity.config import load
from settle.revenue.entity.project import combine, known, signed

OCT, NOV, DEC = date(2026, 10, 31), date(2026, 11, 30), date(2026, 12, 31)


def value(cell):
    return D(cell["value"] if cell["value"] is not None else cell["known_value"])


def test_schedule_groups_cover_only_configured_wallets():
    plan = gb.schedule()
    wallets = {(ch, a) for ch, ws in load("grove")["wallets"].items() for a in ws}
    grouped = [
        (ch, a) for g in plan["cash_groups"] for ch, ws in g.get("wallets", {}).items() for a in ws
    ]
    assert len(grouped) == len(set(grouped))
    assert set(grouped) <= wallets
    assert not plan["cash_groups"][-1].get("wallets")


def basin_fact(shares=999_999_990, total=1_000_000_000, pocket=None):
    plan = gb.schedule()
    pocket = pocket or plan["basin"]["pocket"]
    return dict(
        block=26316188,
        basin=dict(
            status="available",
            pocket=pocket,
            shares=shares,
            total_shares=total,
            balances={pocket: str(100_000_000 * 10**18)},
        ),
    )


def test_basin_is_weighted_by_the_holders_shares():
    plan = gb.schedule()
    stock = known("100000000.00", recognition="closing_balance", refs=["ethereum:1:2:E41"])
    cell = gb._basin(basin_fact(), stock, plan)
    assert value(cell) == D("99999999.0")
    assert cell["basis"] == "basin_share_weighted_pocket_usds"

    moved = gb._basin(basin_fact(pocket="0x" + "1" * 40), stock, plan)
    assert moved["status"] == "unavailable"
    failed = gb._basin(dict(block=1, basin=dict(status="unavailable")), stock, plan)
    assert failed["status"] == "unavailable"


def test_arrakis_counts_the_usdc_leg_only():
    plan = gb.schedule()
    usdc = plan["arrakis"]["token"]
    fact = dict(
        block=26316188,
        arrakis=dict(
            status="available",
            tokens=[usdc, "0xb30fe1cf884b48a22a50d22a9282004f2c5e9406"],
            underlying=["52618345523", str(6 * 10**24)],
        ),
    )
    assert value(gb._arrakis(fact, plan)) == D("52618.345523")


def test_msc_cycles_are_open_at_the_cutoff_of_their_earning_month():
    plan = gb.schedule()
    assert value(gb._settlement(plan, OCT, "receivable")) == D("2170826.00")
    assert value(gb._settlement(plan, OCT, "payable")) == D("8866792.00")
    assert gb._settlement(plan, OCT, "payable")["basis"] == "executed_msc_cycle_for_earning_month"
    # MSC #15 is approved (D-018) but not yet executed: a pending accrual.
    assert value(gb._settlement(plan, NOV, "receivable")) == D("2024753.00")
    assert value(gb._settlement(plan, NOV, "payable")) == D("6611941.00")
    assert gb._settlement(plan, NOV, "receivable")["basis"] == "approved_msc_cycle_pending_execution"
    assert gb._settlement(plan, DEC, "receivable")["status"] == "unavailable"


def test_unexecuted_cycle_without_approval_is_refused():
    plan = gb.schedule()
    pending = next(r for r in plan["sky_settlements"] if r["executed_on"] is None)
    pending.pop("review")
    with pytest.raises(ValueError, match="approved pending review"):
        gb._settlement(plan, NOV, "receivable")


def test_deposit_and_subscription_in_transit_only_at_november_close():
    config = load("grove")
    plan = gb.schedule()
    assert sum(value(c) for c in gb._deposits(config, NOV)) == D(5_250_000)
    assert gb._deposits(config, OCT) == [] and gb._deposits(config, DEC) == []
    assert [value(c) for c in gb._in_transit(plan, NOV, "E14")] == [D("1230727.060456")]
    assert gb._in_transit(plan, DEC, "E14") == []


def test_nonstable_holdings_follow_the_reviewed_schedule():
    plan = gb.schedule()
    assert value(gb._nonstable(plan, OCT)).quantize(D("0.01")) == D("7328000.35")
    assert gb._nonstable(plan, DEC)["status"] == "unavailable"


def expense():
    return dict(
        id="grove-expenses-2026.v1",
        lines=[dict(id="expenses.operating", values={"2026-10": "575783", "2026-11": "575783"})],
    )


def test_accrued_expenses_roll_forward_from_the_reviewed_anchor():
    plan = gb.schedule()
    paid = [dict(id="expenses-paid", metric=known("-648021.27", recognition="receipt"))]
    october = gb._accrued_expenses(plan, OCT, expense(), paid, None)
    assert value(october) == D("1898858.77")

    paid = [dict(id="expenses-paid", metric=known("-548272", recognition="receipt"))]
    prior = dict(revision="r" * 64, cutoff="2026-10-31", metric=october)
    november = gb._accrued_expenses(plan, NOV, expense(), paid, prior)
    assert value(november) == D("1926369.77")
    assert "r" * 64 in november["source_paths"]

    missing = gb._accrued_expenses(plan, NOV, expense(), paid, None)
    assert missing["status"] == "partial"


def native_balance():
    """The subset of entity.build.balance_rows that the Grove ledger rewrites."""
    c = lambda v: known(v, recognition="closing_balance")  # noqa: E731
    rows = [
        row("assets", "Assets", kind="section"),
        row("assets.cash", "Cash", c("28499503"), depth=1),
        row("assets.allocations", "Allocation assets", depth=1),
        row("assets.venue.E14", "AUSD", c("230.525901"), parent="assets.allocations"),
        row("assets.venue.E41", "Basin", known(reason="pending"), parent="assets.allocations"),
        row("assets.other", "Other", known(reason="inventory"), depth=1),
    ]
    subtotal(rows, "assets.allocations", "Allocations", [("assets.venue.E14", 1), ("assets.venue.E41", 1)])
    subtotal(rows, "assets.total", "Total assets", [(k, 1) for k in ("assets.cash", "assets.allocations", "assets.other")])
    rows += [
        row("liabilities.sky", "Debt", c("1336838487")),
        row("liabilities.other", "Other", known(reason="inventory")),
    ]
    subtotal(rows, "liabilities.total", "Total", [("liabilities.sky", 1), ("liabilities.other", 1)])
    rows += [
        row("equity.capital", "Capital", c("25000000")),
        row("equity.retained", "Retained", c("-1702377.35")),
        row("equity.current", "Current", c("100")),
        row("equity.token_awards", "Awards", c("5890449")),
    ]
    subtotal(rows, "equity.total", "Equity", [(k, 1) for k in ("equity.capital", "equity.retained", "equity.current", "equity.token_awards")])
    subtotal(rows, "liabilities_equity.total", "L+E", [("liabilities.total", 1), ("equity.total", 1)])
    subtotal(rows, "balance-gap", "Gap", [("assets.total", 1), ("liabilities_equity.total", -1)])
    return rows


def test_rows_fill_reference_ids_and_keep_every_subtotal_consistent(monkeypatch):
    monkeypatch.setattr(
        gb,
        "_cash_groups",
        lambda evidence, config, plan, measured: {
            g["id"]: known("0", recognition="closing_balance") for g in plan["cash_groups"]
        },
    )
    cash = [dict(id="expenses-paid", metric=known("-548272", recognition="receipt"))]
    stocks = {"E41": known("100000000.00", recognition="closing_balance")}
    prior = dict(revision="r" * 64, cutoff="2026-10-31", metric=known("1898858.77"))
    result = gb.rows(
        native_balance(), NOV, load("grove"), {}, cash, expense(), stocks, basin_fact(), prior
    )
    cells = {r["id"]: r["metric"] for r in result}
    for r in result:
        if r.get("components"):
            expected = combine([signed(cells[t["id"]], t["sign"]) for t in r["components"]])
            assert (expected["value"], expected["known_value"]) == (
                r["metric"]["value"],
                r["metric"]["known_value"],
            ), r["id"]
    assert value(cells["assets.venue.E41"]) == D("99999999.0")
    assert value(cells["assets.venue.E14"]) == D("1230957.586357")
    assert value(cells["reference.balance.ar.sky"]) == D("2024753.00")
    assert value(cells["reference.balance.ap.sky"]) == D("6611941.00")
    assert value(cells["reference.balance.ap.exp"]) == D("1926369.77")
    assert value(cells["liabilities.other"]) == 0
    assert {"assets.receivables", "assets.nonstable", "liabilities.payables"} <= {
        c["id"] for r in result if r.get("components") for c in r["components"]
    }


def test_rows_leave_months_before_the_schedule_unchanged():
    before = native_balance()
    assert gb.rows(before, date(2026, 9, 30), load("grove"), {}, [], expense(), {}, None) == before


FALCONX = "0x94b398acb2fce988871218221ea6a4a2b26cccbc"


def test_falconx_is_outside_the_cluster_and_holds_grove_items_at_cost():
    # D-306: FalconX's working wallet is not a Grove wallet; D-307: what it holds for Grove,
    # seen on-chain, is in Other receivables at cost until it comes back or is expensed.
    plan = gb.schedule()
    assert all(FALCONX not in wallets for wallets in load("grove")["wallets"].values())
    assert all(
        FALCONX not in ws for g in plan["cash_groups"] for ws in g.get("wallets", {}).values()
    )
    held = {
        cutoff: gb._desk(plan, date.fromisoformat(cutoff), "h")
        for cutoff in ("2025-12-31", "2026-01-31", "2026-02-28", "2026-09-30", "2026-10-31", "2026-11-30")
    }
    assert held["2025-12-31"] is None
    assert {k: value(v) for k, v in held.items() if v} == {
        "2026-01-31": D("2254.27"),
        "2026-02-28": D("12380.84"),
        "2026-09-30": D("12380.84"),
        "2026-10-31": D("22448.70"),
        "2026-11-30": D("122448.70"),
    }
    assert "accounting-reference:D-307" in held["2026-11-30"]["source_paths"]


def test_own_pool_trading_is_the_pool_usdc_less_what_grove_put_in():
    # D-305: equity, not income; Grove put 20,000 USDC in, August 2026.
    plan = gb.schedule()
    usdc = plan["arrakis"]["token"]
    fact = dict(
        block=26316188,
        arrakis=dict(status="available", tokens=[usdc, "0x" + "2" * 40], underlying=["52618345523", "1"]),
    )
    assert value(gb._own_pool(fact, plan, OCT)) == D("32618.345523")
    assert gb._own_pool(fact, plan, OCT)["basis"] == "own_pool_usdc_less_put_in"
    assert value(gb._own_pool(fact, plan, date(2026, 7, 31))) == 0
    assert gb._own_pool(dict(block=1), plan, OCT)["status"] == "unavailable"


def test_rows_put_the_own_pool_under_token_buybacks(monkeypatch):
    monkeypatch.setattr(
        gb,
        "_cash_groups",
        lambda evidence, config, plan, measured: {
            g["id"]: known("0", recognition="closing_balance") for g in plan["cash_groups"]
        },
    )
    fact = basin_fact()
    fact["arrakis"] = dict(
        status="available",
        tokens=[gb.schedule()["arrakis"]["token"], "0x" + "2" * 40],
        underlying=["44568345523", "1"],
    )
    cash = [dict(id="expenses-paid", metric=known("-448272", recognition="receipt"))]
    prior = dict(revision="r" * 64, cutoff="2026-10-31", metric=known("2117241.04"))
    result = gb.rows(native_balance(), NOV, load("grove"), {}, cash, expense(), {}, fact, prior)
    by = {r["id"]: r for r in result}
    assert by["equity.buybacks.own_pool"]["parent"] == "equity.buybacks"
    assert by["equity.buybacks"]["components"] == [dict(id="equity.buybacks.own_pool", sign=1)]
    assert value(by["equity.buybacks"]["metric"]) == D("24568.345523")
    assert "equity.buybacks" in {c["id"] for c in by["equity.total"]["components"]}
    assert value(by["reference.balance.ar.other"]["metric"]) == D("122448.70")
