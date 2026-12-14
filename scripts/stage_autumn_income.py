"""One-time amendment of the pinned 2026 income publication. Run via python -m scripts.stage_autumn_income."""

import gzip
import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from scripts.approved_dashboard_release import (
    approved,
    candidates,
    combine,
    digest,
    retained_statements,
    write_release,
)
from settle.revenue.cash_flow.model import amount, total
from settle.revenue.entity.config import load
from settle.revenue.entity.grants import accrued
from settle.revenue.entity.project import known
from settle.revenue.november_expenses import MONTH
from settle.revenue.reporting_expenses import snapshot

DATA = Path(__file__).with_name("grove_autumn_2026.json")
L = "reference.income.L7."
F = L + "fam."


def cents(x):
    return x.quantize(D(".01"))


def grove_inputs(prev, current):
    # MSC revenue is the prime share. actual_rev also contains Sky's share.
    msc = {}
    for venue, line in current["msc"].items():
        cols = [s.strip() for s in line.strip("|").split("|")]
        gross, prime, sky = (D(s.replace("$", "").replace(",", "")) for s in cols[6:9])
        if cols[0] != venue or abs(gross - prime - sky) > D(".01"):
            raise ValueError(f"Bad revenue split for {venue}")
        msc[venue] = prime
    values = {L + k: msc[k] for k in "E9 E10 E11 E12 E13 E20 E22 E30 E43 E44".split()}
    values.update(
        {
            "investment.offchain.gaclo": msc["E21"],
            "investment.offchain.warehouse": msc["E42"],
            "rewards.issuer.agora": msc["E38"],
            "funding.savings": D(0),
        }
    )

    def change(key):
        return D(current["balances"][key]) - D(prev["balances"][key])

    # No curator business (Grove L3). Rebates and revenue shares use earned periods.
    values["revenue.curator_fees"] = D(0)
    values[L + "JAAA rebates"] = D(current["rebates"])
    values[L + "accord"] = D(current["accord"])
    for key in ["E31", "E33", "E34", "E14 (Diamond PAU)"]:
        values[L + key] = cents(change(key) - D(current["flows"]["E14"][key][0]))
    values[L + "E41"] = cents(change("E41") - D(current["basin"]))
    values[L + "JTRSY (Plume)"] = cents(change("JTRSY (Plume)") - D(current["jtrsy_plume_flow"]))
    # D-277. Separate outside rewards from principal and exchange results.
    for key, flows in current["flows"].items():
        principal = D(flows["E14" if key == "E14" else "USDG held (Robinhood)"][0])
        conversion = sum(D(a) + D(b) for a, b in flows.values())
        net = change(key) - principal + conversion
        if key == "E14":
            values[L + "E14"] = cents(net + D(current["pending"]) - msc["E38"])
        else:
            values[L + "groveUSDG (Robinhood)"] = cents(
                change("vault") - D(flows["groveUSDG (Robinhood)"][0])
            )
            values["rewards.issuer.usdg"] = D(current["usdg_receipts"])
            values[L + "USDG held (Robinhood)"] = cents(net - values["rewards.issuer.usdg"])
    # D-119. Remove receipts and opening-price disposals before revaluation.
    gains = D(0)
    for token in sorted(prev["holdings"].keys() | current["holdings"].keys()):
        u, v = map(D, prev["holdings"].get(token, (0, 0)))
        end, balance = map(D, current["holdings"].get(token, (0, 0)))
        delta = end - u
        movement = delta * (v / u if delta < 0 else balance / end) if delta else D(0)
        if token in {"AVAX", "CFG", "PLUME", "MON"}:
            receipt = current["receipts"].get(token, {})
            if D(receipt.get("units", 0)) != max(0, delta):
                raise ValueError(f"Reconcile token movement for {token}")
            value = D(receipt.get("value_at_receipt", 0))
            values["reference.income.L4." + token] = value
            if delta > 0:
                movement = value
        gains += balance - v - movement
    values["statement.gains"] = cents(gains)
    values["reference.income.L4.PLUME"] += D(current["plume_cash"])
    return values


def amend_grove(lines, month, data):
    source = data[month]
    inputs = grove_inputs(data["2026-09" if month == "2026-10" else "2026-10"], source)
    if amount(lines["investment.rwa.jaaa"]["values"][month]) != D(
        source["msc"]["E8"].split("|")[8].strip().strip("$").replace(",", "")
    ):
        raise ValueError("JAAA control differs")
    for key, value in inputs.items():
        cell = known(
            str(value),
            refs=[data["settlement_reports"], data["accounting_reference"], digest(source)],
            quality="estimate"
            if key
            in {"statement.gains", "reference.income.L4.PLUME", "investment.offchain.warehouse"}
            else "supported",
            recognition="receipt"
            if key.startswith(("investment.offchain.", "rewards.issuer.", "reference.income.L4."))
            else "accrual",
        )
        cell["basis"] = (
            "grove_sky_only_funding"
            if key == "funding.savings"
            else "grove_settlement_and_wallet_replay"
        )
        lines[key]["values"][month] = cell

    def add(key, *ids):
        lines[key]["values"][month] = total(
            [
                (
                    i.lstrip("-"),
                    -1 if i.startswith("-") else 1,
                    lines[i.lstrip("-")]["values"][month],
                )
                for i in ids
            ]
        )

    add(
        "revenue.other_rewards",
        *["reference.income.L4." + t for t in ("AVAX", "PLUME", "CFG", "MON")],
    )
    add("statement.rewards", "revenue.other_rewards")
    add(
        "statement.noninterest_income",
        "statement.demand",
        "revenue.curator_fees",
        "revenue.other_rewards",
        "statement.gains",
    )
    add("statement.cost_of_capital", "funding.sky.net", "funding.savings")
    add(F + "JAAA", "investment.rwa.jaaa", L + "E20", L + "JAAA rebates")
    add(F + "Galaxy", "investment.offchain.gaclo", "investment.offchain.warehouse")
    add(F + "JTRSY", L + "E9", L + "E41", L + "JTRSY (Plume)")
    add(
        F + "Morpho vaults",
        *[k for k in lines if k.startswith("investment.morpho.")],
        L + "E43",
        L + "groveUSDG (Robinhood)",
    )
    add(F + "Uniswap v3", *[L + k for k in ("E12", "E44", "E30", "E33")])
    add(F + "Curve", L + "E11")
    add(F + "AUSD", *[L + k for k in ("E14", "E14 (Diamond PAU)", "E31", "E34")])
    add("statement.family.morpho_vaults", F + "Morpho vaults")
    add(
        "statement.family.rwa_funds",
        F + "JAAA",
        F + "JTRSY",
        "investment.rwa.stac",
        L + "E10",
        L + "E22",
    )
    add("statement.family.offchain_lending", F + "Galaxy")
    add(
        "statement.family.allocation_rewards",
        "rewards.reviewed_lending",
        "rewards.issuer.agora",
        "rewards.issuer.usdg",
    )
    add(
        "statement.investment_income",
        "statement.family.aave_v3",
        "statement.family.morpho_vaults",
        "statement.family.maple",
        "statement.family.rwa_funds",
        "statement.family.offchain_lending",
        F + "Curve",
        F + "Uniswap v3",
        F + "AUSD",
        L + "USDG held (Robinhood)",
        L + "E13",
        L + "accord",
        "statement.family.allocation_rewards",
    )
    # Explicit venue rows replace the old catch-all; never display both.
    lines["investment.reviewed_income"]["values"][month] = known(reason="Itemised by venue")
    add(
        "statement.net_interest_income", "statement.investment_income", "-statement.cost_of_capital"
    )
    add("statement.net_revenue", "statement.noninterest_income", "statement.net_interest_income")


def reconcile_spark_october(lines):
    """Retain the original fee valuation. Recheck coverage against all swept tokens."""
    from types import SimpleNamespace

    from settle.revenue.spark_onchain import (
        ETH_ALM,
        OTHER_NONSTABLE_RESERVES,
        SPWETH,
        STABLE_RESERVES,
        TREASURIES,
        WETH,
    )
    from settle.revenue.spark_treasury import OPS, uncovered_fees

    proof = json.loads(DATA.with_name("spark_oct_reserves.json").read_text())
    logs = proof["transfers"]
    if (
        (proof["chain_id"], proof["start_block"], proof["end_block"]) != (1, 26093738, 26316188)
        or len({(r["block"], r["index"]) for r in logs}) != 40
        or len(logs) != 40
    ):
        raise ValueError("October sweep evidence incomplete")
    if any(
        r["sender"] not in TREASURIES
        or r["recipient"] not in {ETH_ALM, OPS}
        or not 26093738 <= r["block"] <= 26316188
        for r in logs
    ):
        raise ValueError("Receipt outside reviewed scope")
    unknown, savings = uncovered_fees(
        [
            SimpleNamespace(
                data=hex(int(r["raw"])),
                address=r["token"],
                topic2=r["recipient"],
                block_number=r["block"],
                log_index=r["index"],
            )
            for r in logs
        ],
        {*STABLE_RESERVES, *OTHER_NONSTABLE_RESERVES, SPWETH, WETH["ethereum"]},
    )
    if unknown or len(savings) != 1 or savings[0]["symbol"] != "spsDAI":
        raise ValueError("Unexpected October treasury receipt")
    fee = "fees.sparklend.nonstable"
    leaf = lines[fee]["values"]["2026-10"]
    if leaf["reason"] != "unvalued_reserve_fee_tokens" or leaf["known_value"] is None:
        raise ValueError("Recheck fee coverage before amending")
    for key in (
        fee,
        "fees.sparklend",
        "statement.noninterest_income",
        "statement.net_revenue",
        "statement.net_income",
    ):
        line = lines[key]
        cell = line["values"]["2026-10"]
        if key != fee:
            cell["missing_components"].remove(fee)
        if not cell.get("missing_components"):
            cell.update(
                status="available", value=cell["known_value"], known_value=None, reason=None
            )
        cell["source_paths"].append("scripts/spark_oct_reserves.json#" + digest(proof))
    # Other partial periods still contribute the same missing component to YTD.
    lines[fee]["total"]["missing_components"].remove("2026-10")


def amend(report, view, income=None):
    prime = report["prime"]
    lines = {r["id"]: r for r in report["lines"]}
    periods = {p["key"]: p for p in report["periods"]}
    months = ["2026-10", MONTH] if prime == "grove" else [MONTH]
    if any(periods[m]["state"] != "complete" or periods[m]["stale"] for m in months):
        raise ValueError("Require closed, current periods")
    if prime == "spark":
        reconcile_spark_october(lines)
        report["shared_expense_input"] = snapshot(prime, 2026)
        return
    if view == "income":
        schedule = snapshot(prime, 2026)
        for row in schedule["snapshot"]["lines"]:
            value = row["values"][MONTH]
            if value is not None:
                cell = known(value, quality="estimate", refs=[schedule["revision_id"]])
                cell["basis"] = "provisional_november_budget_and_incentives"
                lines[row["id"]]["values"][MONTH] = cell
        if prime == "grove":
            # The pinned layout predates the native grant child. Add it once at
            # each level of the budget and leave the staff breakdown unchanged.
            data = json.loads(DATA.read_text())
            for month in months:
                amend_grove(lines, month, data)
                grant = accrued(
                    load(prime)["contributor_grant"],
                    date.fromisoformat(periods[month]["actual_cutoff"]),
                )
                budget = {r["id"]: r["values"][month] for r in schedule["snapshot"]["lines"]}
                for key in ("expenses.compensation", "expenses.operating", "expenses.total"):
                    base = lines[key]["values"][month]
                    if cents(amount(base)) != cents(D(budget[key])):
                        raise ValueError(f"Check existing contributor expense for {month} {key}")
                    lines[key]["values"][month] = total([("budget", 1, base), ("grant", 1, grant)])
        for month in months:
            lines["statement.noninterest_expense"]["values"][month] = lines["expenses.total"][
                "values"
            ][month]
            lines["statement.net_income"]["values"][month] = total(
                [
                    (k, sign, lines[k]["values"][month])
                    for k, sign in [
                        ("statement.net_revenue", 1),
                        ("statement.noninterest_expense", -1),
                    ]
                ]
            )
        report["totals_through"] = "2026-11-30"
        changed = set(lines)
    else:
        source = {r["id"]: r for r in income["lines"]}
        changed = {"net-income"}
        for month in months:
            if periods[month]["actual_cutoff"] != next(
                p["actual_cutoff"] for p in income["periods"] if p["key"] == month
            ):
                raise ValueError("Income and cash cutoffs differ")
            lines["net-income"]["values"][month] = source["statement.net_income"]["values"][
                month
            ].copy()
        if prime == "osero":
            lines["expenses-booked"]["values"][MONTH] = source["expenses.total"]["values"][
                MONTH
            ].copy()
            changed.add("expenses-booked")
            for key in ["net-operating", "net-cash-change", "reconciliation-gap"]:
                row = lines[key]
                before = amount(row["values"][MONTH])
                after = total(
                    [
                        (t["id"], t["sign"], lines[t["id"]]["values"][MONTH])
                        for t in row["components"]
                    ]
                )
                if abs(amount(after) - before) > D(".000001"):
                    raise ValueError("Noncash expense should cancel")
                row["values"][MONTH] = after
                changed.add(key)
    for k in changed:
        row = lines[k]
        for month in months:
            row["values"][month]["source_ref"] = periods[month]["revision"]
        elapsed = [
            row["values"][m]
            for m, p in periods.items()
            if p["state"] != "future"
            and (view != "income" or p["expected_cutoff"] <= report["totals_through"])
            and row["values"][m].get("applicability") != "not_applicable"
        ]
        if elapsed:
            row["total"] = combine(elapsed)


def stage():
    root = approved.ROOT
    if (
        approved.release_pointer(root)[0]["release"]
        != "89e0f50040d58e8f316446007c665c97c814c0023611995ad7e3cb13ad2a0609"
    ):
        raise ValueError("Rebase and review against the new approved release first")
    entries = {
        (m["prime"], m["view"]): (m, b) for m, b in retained_statements(root, approved.SCOPES)
    }
    for prime in ("grove", "osero", "spark"):
        income = None
        for view in ["income"] if prime == "spark" else ["income", "cash-flow"]:
            meta, body = entries[prime, view]
            report = approved.validate_statement(body, meta)
            amend(report, view, income)
            report.pop("report_hash", None)
            report["report_hash"] = digest(report)
            if view == "income":
                income = report
            revision, compressed = candidates.project(
                report, prime, 2026, view, date.fromisoformat(meta["as_of"])
            )
            entries[prime, view] = ({**meta, "revision": revision}, gzip.decompress(compressed))
    write_release(
        root,
        list(entries.values()),
        "Grove autumn settlement and wallet replay; November provisional expenses",
        "HEAD",
    )


if __name__ == "__main__":
    stage()
