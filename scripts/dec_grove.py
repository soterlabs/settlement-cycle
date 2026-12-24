"""Restage grove through November against the pinned December publication."""

import json
from collections import defaultdict
from decimal import Decimal as D
from itertools import pairwise
from pathlib import Path
from sys import argv

from scripts import stage_sheet_december_decisions as stage

BASE = "373bc48825c6dcd6f597f449eca447dc0f2057ac05d3febf86d9aeb20cb2394f"
DATA = json.loads(Path(__file__).with_name("dec_grove_reconciliation_evidence.json").read_text())
SOURCE = DATA["source"]


def grove_replay(reports):
    """D-306: remove the desk's own assets and payments. D-259 receipts already hit income."""
    balance = reports["grove", "balance-sheet"]
    cash = reports["grove", "cash-flow"]
    income = reports["grove", "income"]
    deltas = defaultdict(D)
    for m, holdings in DATA["desk_assets"].items():
        value = sum(D(h["price"]) * D(h["units"]) for h in holdings)
        for key in ("assets.nonstable", "assets.total", "balance-gap"):
            deltas[key, m] -= value
    stage.move(
        balance, deltas, SOURCE + "grove/balance_sheet_reads_by_month.json", aggregation="last"
    )
    cf = stage.by_id(cash)
    changes = defaultdict(D)
    swaps = defaultdict(D)
    seen = set()
    for leg in DATA["grove_logs"]:
        m = leg["month"]
        ref = f"ethereum:{leg['tx']}:{leg['index']}"
        if ref in seen or leg["wallet"] not in (leg["sender"], leg["recipient"]):
            raise ValueError("Invalid cash log")
        seen.add(ref)
        kind = leg["kind"]
        amount = D(leg["raw"]) / 10**6 * (1 if leg["recipient"] == leg["wallet"] else -1)
        if kind == "desk":
            key = "allocation-changes"
            if ref not in cf[key]["values"][m]["source_paths"]:
                raise ValueError("Desk leg not in base")
            amount = -amount
        else:
            if any(ref in r["values"][m].get("source_paths", []) for r in cf.values()):
                raise ValueError("Receipt already booked")
            key = {
                "receipt": "external-receipts",
                "swap": "external-receipts",
                "investment": "investments",
            }[kind]
            if kind == "swap":
                swaps[m] += amount
        cf[key]["values"][m]["source_paths"].append(("excluded:" if kind == "desk" else "") + ref)
        for row in (
            key,
            "net-operating" if key == "external-receipts" else "net-investing",
            "net-cash-change",
            "closing-cash",
        ):
            changes[row, m] += amount
        for row in ("reconciliation-gap", "unclassified-net"):
            changes[row, m] -= amount
    source = SOURCE + "grove/operating_ledger.json"
    lines = stage.by_id(income)
    key = "other_income.stablecoin_swaps"
    stage.fill(income, lines[key], swaps, "D-284", "accrual")
    lines["statement.other_income"]["components"].append(dict(id=key, sign=1))
    stage.move(
        income,
        {(k, m): v * sign for m, v in swaps.items() for k, sign in stage.GROVE_RECEIPTS},
        source,
    )
    stage.grove_income_ties(income)
    for m, v in swaps.items():
        changes["net-income", m] += v
        stage.move(
            balance,
            {(k, at): v * sign for k, sign, at in stage.through(balance, m, *stage.GROVE_EQUITY)},
            source,
            aggregation="last",
        )
    stage.move(cash, changes, source)


OBS = json.loads(Path(__file__).with_name("dec_grove_inputs.json").read_text())


def token_book(rows):
    units = defaultdict(D)
    values = defaultdict(D)
    for r in rows:
        units[r["token"]] += D(r["units"])
        values[r["token"]] += D(r["value"] or 0)
    return units, values


def token_changes(month, previous):
    start, a = token_book(OBS["wallets"][previous])
    end, b = token_book(OBS["wallets"][month])
    gain = expense = D(0)
    receipts = {}
    for token in sorted(set(start) | set(end) | {"MON", "CFG", "AVAX", "PLUME"}):
        change = end[token] - start[token]
        opening = a[token] / start[token] if start[token] else D(0)
        closing = b[token] / end[token] if end[token] else opening
        if token == "MON":
            # D-307. Merkl income held as a receivable, no subsequent repricing.
            receipts[token] = sum(
                (
                    D(r["units"]) * D(r["price"])
                    for r in OBS["receipts"]
                    if r["token"] == token and r["month"] == month
                ),
                D(0),
            )
            continue
        movement = b[token] - a[token]
        if token == "ETH" and month == "2026-07":
            # D-007. CoW purchase 0xa58a9845 and provisional gas spend 0xa32bfd7e.
            change -= D("2.173867060388901") - 1
            expense += D("1899.15390606")
            movement -= 4000 - expense
        spent = min(change, 0) * opening
        expense -= spent
        incoming = max(change, 0) * closing
        if token in {"CFG", "AVAX", "PLUME"}:
            legs = [r for r in OBS["receipts"] if r["month"] == month and r["token"] == token]
            extra = change - sum(D(r["units"]) for r in legs)
            incoming = (
                sum(
                    D(r["units"]) * D(r["price"] if r["price"] is not None else closing)
                    for r in legs
                )
                + max(extra, 0) * closing
            )
            receipts[token] = incoming
        elif incoming > D("0.005"):
            raise ValueError("Check non-partner token receipt")
        gain += movement - incoming - spent
    return receipts, gain, expense


def grove_tokens(reports):
    income, cash, bs = (reports["grove", s] for s in ["income", "cash-flow", "balance-sheet"])
    lines = stage.by_id(income)
    changes, cf, stocks = defaultdict(D), {}, defaultdict(D)
    months = sorted(OBS["wallets"])
    for prev, m in pairwise(months):
        receipts, gain, expense = token_changes(m, prev)
        net = D(0)
        for token, value in receipts.items():
            key = "reference.income.L4." + token
            if token == "PLUME" and m in {"2026-04", "2026-06", "2026-10"}:
                continue  # USDC proceeds retained on the existing line
            delta = round(value, 2) - D(lines[key]["values"][m]["value"])
            changes[key, m] += delta
            changes["revenue.other_rewards", m] += delta
            net += delta
        delta = round(gain, 2) - D(lines["statement.gains"]["values"][m]["value"])
        changes["statement.gains", m] += delta
        net += delta
        for key, sign in stage.GROVE_RECEIPTS:
            changes[key, m] += net * sign
        for key in [
            "expenses.technology",
            "expenses.operating",
            "expenses.total",
            "statement.noninterest_expense",
            "adjusted.total_expenses",
            "adjusted.expenses",
        ]:
            changes[key, m] += round(expense, 2)
        net -= round(expense, 2)
        for key in ["statement.net_income", "adjusted.net_income"]:
            changes[key, m] -= round(expense, 2)
        # Direct operating cash uses transfers, not the memorandum net-income row.
        cf["net-income", m] = net
        for k, sign, at in stage.through(bs, m, *stage.GROVE_EQUITY):
            stocks[k, at] += net * sign
    source = SOURCE + "grove/reference/partner_token_receipts_priced_2026-12-11.json"
    stage.move(income, changes, source)
    stage.grove_income_ties(income)
    stage.move(bs, stocks, source, aggregation="last")
    stage.move(cash, cf, source)


def grove_venues(reports):
    income, cash, bs = (reports["grove", s] for s in ["income", "cash-flow", "balance-sheet"])
    data = json.loads(Path(__file__).with_name("dec_e4.json").read_text())["months"]
    lines = stage.by_id(income)
    changes, cf, stocks = defaultdict(D), {}, defaultdict(D)
    # D-307. Trade at par, proceeds at the desk. Avoid removing this twice.
    if D(lines["reference.income.L7.E31"]["values"]["2026-01"]["value"]) != D("-16.37"):
        raise ValueError("Check existing Monad sale")
    moves = {"2026-01": (["reference.income.L7.E31", "reference.income.L7.fam.AUSD"], D("16.37"))}
    for prev, m in [("2026-09", "2026-10"), ("2026-10", "2026-11")]:
        r = data[m]
        revenue = (
            D(r["assets"] - data[prev]["assets"]) / 10**6 - D(r["moved_in"]) + D(r["moved_out"])
        )
        key = "investment.morpho.grove_usdc"
        moves[m] = (
            [key, "statement.family.morpho_vaults", "reference.income.L7.fam.Morpho vaults"],
            revenue - D(lines[key]["values"][m]["value"]),
        )
    # D-303: use the Sky share from the settlement, rather than resetting
    # every fixed SDE to zero. A pending redemption spans these two closes.
    positions = OBS["buidl"]
    for prev, m in [("2026-07", "2026-08"), ("2026-08", "2026-09")]:

        def nav(period):
            item = positions[period]
            return D(item["position"]) + D(item["pending"])

        net = (
            nav(m)
            - nav(prev)
            - D(positions[m]["inflow"])
            - sum(D(x["amount"]) for x in positions[m]["sky_parts"])
        )
        key = "reference.income.L7.E10"
        moves[m] = ([key], round(net, 2) - D(lines[key]["values"][m]["value"]))
    for m, (keys, delta) in moves.items():
        for key in [
            *keys,
            "statement.investment_income",
            "statement.net_interest_income",
            "statement.net_operating_revenue",
            "statement.net_revenue",
            "statement.net_income",
            "adjusted.net_income",
        ]:
            changes[key, m] += delta
        cf["net-income", m] = delta
        for k, sign, at in stage.through(bs, m, *stage.GROVE_EQUITY):
            stocks[k, at] += delta * sign
    for report, delta, agg in [(bs, stocks, "last"), (income, changes, None), (cash, cf, None)]:
        stage.move(
            report, delta, SOURCE + "grove/venue_inflows.json + dec_e4.json", aggregation=agg
        )
    stage.grove_income_ties(income)


def amend(docs):
    reports = {("grove", k): v for k, v in docs.items()}
    grove_replay(reports)
    grove = docs["balance-sheet"]
    opening = sum(map(D, DATA["grove_2025_income"].values()))
    old = D("-1702377.35")
    changes = {
        (key, m): sign * (opening - old)
        for key, sign, m in stage.through(grove, "2026-01", *stage.GROVE_EQUITY)
    }
    stage.move(
        grove, changes, SOURCE + "grove/statements_by_month.json#net_income", aggregation="last"
    )
    grove_tokens(reports)
    grove_venues(reports)


if __name__ == "__main__":
    from scripts.dec_release import stage_prime

    stage_prime("grove", BASE, amend, argv[1])
