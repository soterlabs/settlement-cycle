"""Restage spark through November against the pinned December publication."""

import csv
import json
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from sys import argv

from scripts import stage_sheet_december_decisions as stage
from settle.revenue import spark_stable_scope
from settle.revenue.financial import metric

PREDECESSOR = "2efbc7b53767fe6ceac815c28550d1f6dcfe4444b7f229fe560c002e4e2623c7"
BASE = "373bc48825c6dcd6f597f449eca447dc0f2057ac05d3febf86d9aeb20cb2394f"
DATA = json.loads(Path(__file__).with_name("dec_spark_reconciliation_evidence.json").read_text())
SOURCE = DATA["source"]


def transit(record):
    legs = record["legs_open_at_the_month_end"]
    if len(set(r["tx"] for r in legs)) != len(legs):
        raise ValueError("Duplicate sUSDS bridge leg")
    units = sum(D(r["susds"]) for r in legs)
    if abs(units - D(record["susds_units_in_transit"])) > D("0.000001"):
        raise ValueError("Missing bridge leg")
    return units * D(record["usds_per_susds_at_the_ethereum_month_end_block"])


def expenses(report):
    """D-007. No staff function assumed. Keep noncash wstETH out of cash and SPK."""
    shared = report["shared_expense_input"]
    data = shared["snapshot"]
    if data["id"] != "spark-expenses-2026.v4":
        raise ValueError("Unexpected expense base")
    lines = stage.by_id(data)
    row = dict(
        id="expenses.compensation.in_kind",
        label="In-kind compensation (wstETH)",
        parent="expenses.compensation",
        source_row=lines["expenses.compensation"]["source_row"],
        values={
            m: "0" if v is not None else None
            for m, v in lines["expenses.compensation"]["values"].items()
        },
    )
    data["lines"].append(row)
    lines[row["id"]] = row
    deltas = defaultdict(D)

    def charge(key, month, value):
        deltas[month] += value
        while key:
            line = lines[key]
            line["values"][month] = str(D(line["values"][month]) + value)
            key = line["parent"] or ("expenses.total" if key != "expenses.total" else None)

    for item in DATA["payouts"].values():
        key = {"wstETH": row["id"], "ETH": "expenses.technology"}[item["token"]]
        amount = D(item["units"]) * D(item["eth_usd_chainlink"]) * D(item["steth_per_wsteth"])
        charge(key, item["month"], amount.quantize(D(".01")))
    for item in DATA["gas"]:
        charge("expenses.technology", item["month"], D(item["usd"]))
    data["id"] = "spark-expenses-2026.v5"
    data["source"]["in_kind"] = [
        SOURCE + "reference/token_payouts_value_when_sent.json",
        SOURCE + "nonstable_rollforward.json",
    ]
    shared["revision_id"] = sha256(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    return deltas


def savings(report):
    lines = stage.by_id(report)
    parents = stage.component_parents(report)
    changes = {}
    out = {}
    for month, eth in DATA["eth"].items():
        scope = spark_stable_scope.monthly(month + ("-31" if month.endswith("10") else "-30"))
        for asset, value in scope["adjustments"].items():
            key = "funding.savings.venue.scope." + asset
            if stage.has_amount(report, key, month):
                raise ValueError("Scope adjustment already present")
            lines[key]["values"][month] = dict(
                metric(
                    0,
                    basis="satellite_outside_depositor_accrual",
                    source_paths=[SOURCE + "savings_vaults.json", scope["proof"]],
                ),
                recognition="accrual",
                quality="estimate",
            )
            stage.push(changes, key, month, D(value), parents)
        key = "funding.savings.venue.S58"
        # D-133 prices interest only, using the month-end feed.
        delta = D(eth["eth_usd"]) * D(eth["interest_eth"]) - D(lines[key]["values"][month]["value"])
        lines[key]["values"][month] = dict(
            metric(
                lines[key]["values"][month]["value"],
                basis="outside_interest_at_closing_chainlink_price_D133",
                source_paths=[sha256(json.dumps(eth, sort_keys=True).encode()).hexdigest()],
            ),
            recognition="accrual",
            quality="supported",
        )
        stage.push(changes, key, month, delta, parents)
        out[month] = changes["funding.savings", month]
    stage.move(report, changes, SOURCE + "savings_vaults.json")
    return out


def held_gains(report):
    """D-007 / D-250. Exclude user inventory, ALM ETH and reserve-factor tokens."""
    previous = D(DATA["staked"]["2025-12"])
    amounts = {}
    for month in sorted(DATA["staked"])[1:]:
        closing = D(DATA["staked"][month])
        held = [item["months"].get(month, {}) for item in DATA["held"]]
        movement = sum(
            D(item.get("price_change", 0)) - D(item.get("staked_value", 0)) for item in held
        )
        disposal = sum(
            D(p["value_when_sent"]) - D(p["carrying_value"])
            for p in DATA["payouts"].values()
            if p["month"] == month
        )
        amounts[month] = movement + closing - previous + disposal
        previous = closing

    key = "revaluation.funded_wallets"
    proof = sha256(json.dumps(DATA, sort_keys=True).encode()).hexdigest()
    cells = {}
    for month in stage.elapsed(report):
        cell = metric(reason="Outside covered dates")
        if month in amounts:
            cell = metric(
                amounts[month],
                basis="D007_controlled_wallet_prices_and_disposals",
                source_paths=["accounting-reference:D-007", proof],
            )
            cell.update(recognition="accrual", quality="estimate")
        cells[month] = cell
    parent = stage.by_id(report)["gains.other_reserves"]
    parent["components"].append(dict(id=key, sign=1))
    total = dict(
        metric(reason="Through November"),
        known_value=str(sum(amounts.values())),
        status="partial",
        recognition="accrual",
        quality="estimate",
    )
    report["lines"].insert(
        report["lines"].index(parent),
        dict(
            id=key, label="Funded wallet revaluation", aggregation="leaf", values=cells, total=total
        ),
    )
    changes = {}
    parents = stage.component_parents(report)
    for m, amount in amounts.items():
        stage.push(changes, parent["id"], m, amount, parents)
    stage.move(report, changes, SOURCE + "nonstable_rollforward.json")
    return amounts


def user_inventory(balance):
    """Remove only the Rewards multisig's Lido inventory in the captured wallet reads."""
    reads = json.loads(Path("src/settle/revenue/spark_staked_sky.json").read_text())
    changes = {}
    parents = stage.component_parents(balance)
    for m, proof in reads.items():
        cell = stage.by_id(balance)["nonstable"]["values"][m]
        if "controlled_wsteth" not in {c["id"] for c in cell["components"]}:
            raise ValueError(f"{m}: no controlled wstETH to separate")
        w = proof["wallets"]
        usd = D(w["reward_wst"]) * D(w["rate"]) * D(w["eth"]) / 10**44
        stage.push(changes, "nonstable", m, -usd, parents)
    stage.move(balance, changes, "D-249: spark_staked_sky.json/reward_wst")


def spark_cash(reports):
    """Replace the venue legs together. Never derive cash flows from a reconciliation gap.

    Keep the dashboard's separate direct-principal row. D-272 leaves Anchorage interest
    inside net income and the remaining venue cash in investing. Maple is paid outside
    the venue ledger. D-285 separates the DevCo's temporary 3F deposits from allocations.
    """
    cash = reports["spark", "cash-flow"]
    cf = stage.by_id(cash)
    income = stage.by_id(reports["spark", "income"])
    changes = {}
    reviewed = (
        Path(__file__).resolve().parents[1]
        / "src/settle/revenue/cash_flow/reviewed-receipts.spark-2026.v1.json"
    )
    (staking,) = [
        r
        for r in json.loads(reviewed.read_text())["records"]
        if r["tx_hash"] == "0xa6603dc8038b456b4d6ced1db46811352811f2954721f0f36033b42341769575"
        and r["log_index"] == 188
    ]
    for m, record in DATA["spark_cash"].items():

        def amount(key, lines=cf, m=m):
            cell = lines[key]["values"][m]
            return D(cell["value"] if cell["value"] is not None else cell["known_value"])

        venue = sum(D(received) - D(paid) for received, paid in record["venues"].values())
        # D-302: only cash on the vault side. For USDG the ALM funds the
        # idle vault, which has no allocation withdrawals during these closes.
        u = record["usdg"]
        forwarded = D(u["closing"]) - D(u["opening"]) - D(u["net_deposits"])
        if forwarded < 0:
            raise ValueError("Check USDG taker movements")
        gross = venue + D(record["pyusd_vault"]) + forwarded - amount("sky-direct-deployments")
        # No separate row 14 under D-272. Rebuild the venue scope as a whole,
        # without touching the actual deposits, withdrawals or Sky draws.
        # The retained bridge reverses staking income. Keep the actual reward receipt.
        reward = D(staking["amount_usd"]) if m == "2026-03" else D(0)
        if reward:
            assert reward == D(
                cf["earned-not-received"]["values"][m]["sky_staking_income_component"]["value"]
            )
            cf["external-receipts"]["values"][m]["source_paths"].append(
                "ethereum:" + staking["tx_hash"]
            )
        stage.cash_delta(
            cash, changes, "external-receipts", m, reward - amount("external-receipts")
        )
        stage.cash_delta(
            cash,
            changes,
            "allocation-changes",
            m,
            gross - amount("investment.anchorage", income) - amount("allocation-changes"),
        )
        changes["gross-allocation-cash", m] = gross - amount("gross-allocation-cash")
        # D-272: Sky's direct income is in MSC debt, but is not Spark's cost.
        stage.cash_delta(
            cash, changes, "sky-settlement-noncash", m, -D(record["sky_direct_income"])
        )
        for leg in record["steakhouse"]:
            stage.cash_delta(cash, changes, "investments", m, D(leg["value"]))
            cf["investments"]["values"][m]["source_paths"].append(
                f"ethereum:{leg['tx']}:{leg['log_index']}"
            )
        # earned-not-received already reverses 3F income.
    stage.move(cash, changes, SOURCE + "net_change_in_allocations.json (D-272, D-285, D-302)")


OBS = json.loads(Path(__file__).with_name("dec_spark_inputs.json").read_text())


def swap_results():
    # D-277. Swap logs from the RLUSD/USDS PoolManager, each matched to
    # both signed ERC-20 transfers across the Ethereum ALM boundary.
    seen = set()
    totals = defaultdict(int)
    with Path(__file__).with_name("dec_rlusd.csv").open() as f:
        for row in csv.DictReader(f):
            log = row["transaction"], int(row["swap_log"])
            block = int(row["block"])
            a, b = int(row["rlusd_wei"]), int(row["usds_wei"])
            if log in seen or not 26093737 < block <= 26531541 or a * b >= 0:
                raise ValueError("Check RLUSD swap")
            seen.add(log)
            totals["2026-10" if block <= 26316188 else "2026-11"] += a + b
    return {m: D(n) / 10**18 for m, n in totals.items()}


def weth_yield():
    legs = json.loads(Path(__file__).with_name("dec_weth.json").read_text())
    seen = set()
    net = defaultdict(int)
    alm = "0x1601843c5e9bc251a3272907010afa41fa18347e"
    market = "0x59cd1c87501baa753d0b5b5ab5d8416a45cd71db"
    for leg in legs:
        ident = leg["tx"], leg["index"]
        if (
            ident in seen
            or {leg["sender"], leg["recipient"]} != {alm, market}
            or not 26093737 < leg["block"] <= 26531541
        ):
            raise ValueError("Invalid WETH flow")
        seen.add(ident)
        m = "2026-10" if leg["block"] <= 26316188 else "2026-11"
        net[m] += leg["units"] * (1 if leg["sender"] == alm else -1)
    for prev, m in pairwise(sorted(OBS["weth"])):
        pos = OBS["weth"][m]
        units = D(pos["units"])
        earned = units - D(OBS["weth"][prev]["units"]) - D(net[m]) / 10**18
        yield m, round(earned * D(pos["value"]) / units, 2)


def loan_and_vault_yield():
    seen = set()
    for x in OBS["lending"]:
        # D-122 and D-228. Maple share units are already paired with cash.
        # Reserve sweeps and the March SubProxy transfer are not supply yield.
        ident = x["venue"], x["month"]
        if ident in seen:
            raise ValueError("Duplicate position")
        seen.add(ident)
        yield (
            "investment.venue." + x["venue"],
            x["month"],
            D(x["closing"])
            - D(x["opening"])
            - D(x["inflow"])
            - sum(map(D, x["non_yield"].values())),
        )


def pyusd_spread(income):
    lines = stage.by_id(income)
    key = "investment.venue.pyusd_conversion"

    amounts = {r["month"]: D(r["coin"]) - D(r["cash"]) for r in OBS["pyusd"]}
    if len(amounts) != 11 or key in lines:
        raise ValueError("Check PYUSD coverage")
    cells = {}
    for m in stage.elapsed(income):
        if m not in amounts:
            cells[m] = metric(reason="Outside conversion replay")
            continue
        cells[m] = dict(
            metric(
                amounts[m],
                basis="D277_coin_value_less_cash",
                source_paths=[
                    "accounting-reference:D-277",
                    sha256(json.dumps(OBS["pyusd"], sort_keys=True).encode()).hexdigest(),
                ],
            ),
            recognition="investment_return",
            quality="estimate",
        )
    total = dict(
        metric(reason="Through November"),
        known_value=str(sum(amounts.values())),
        status="partial",
        recognition="investment_return",
        quality="estimate",
    )
    label = "PYUSD conversion result"
    income["lines"].append(dict(id=key, label=label, aggregation="leaf", values=cells, total=total))
    rows = income["statement_rows"]
    pos = next(i for i, r in enumerate(rows) if r["id"] == "rewards.issuer.pyusd")
    rows.insert(pos + 1, dict(rows[pos], id=key, label=label, metric_id=key))
    lines["statement.interest"]["components"].append(dict(id=key, sign=1))
    return amounts


def spark_positions(reports, anchorage=False):
    income, cash, bs = (reports["spark", s] for s in ["income", "cash-flow", "balance-sheet"])
    parents = stage.component_parents(income)
    stock_parents = stage.component_parents(bs)
    lines = stage.by_id(income)
    changes, cf, stocks = {}, {}, {}
    amounts = defaultdict(D)
    paths = {
        "S32": "susds.ethereum",
        "S24": "amm.curve.susds_usdt",
        "S25": "amm.curve.pyusd_usds",
        "S61": "amm.uniswap_v4.pyusd_usds",
        "S66": "amm.uniswap_v4.rlusd_usds",
        "S23": "anchorage",
        "S37": "susds.base",
        "S43": "susds.arbitrum",
        "S47": "susds.optimism",
        "S51": "susds.unichain",
        "TRANSIT": "susds.transit",
        "PSM3": "psm3.susds",
    }
    seen = set()
    for r in OBS["positions"]:
        v, m = r["venue"], r["month"]
        if v == "S23" and (not anchorage or m != "2026-03"):
            continue
        if (v, m) in seen:
            raise ValueError("Duplicate position")
        seen.add((v, m))
        if v in {"S10", "S11", "S65", "S12", "S13", "S34"}:
            # D-030: the closing balance already contains all minted fee shares.
            # Remove gross fees here. The published components add self fees to yield
            # and present third-party fees separately in curator revenue.
            key = "audit.net_supply." + v
            for prefix in ("audit.self_curation.", "fees.curator."):
                amounts[key, m] -= D(lines[prefix + v]["values"][m]["value"])
            lines[key]["values"][m]["basis"] = "closing_less_opening_less_inflow_and_minted_fees"
        else:
            key = "investment." + paths[v.split("-")[0]]
        if v == "S24":
            amounts[key, m] -= D(OBS["curve_sky"][m])
        if v == "S23":
            lines[key]["values"][m].update(
                quality="estimate",
                reason="Provisional March escrow funding netted under D-196, economic purpose unconfirmed",
            )
        amounts[key, m] += D(r["closing_value"]) - D(r["opening_value"]) - D(r["inflow"])
    for m, result in swap_results().items():
        key = "investment.venue.rlusd_conversion"
        cell = lines[key]["values"][m]
        if cell["basis"] != "Outside reviewed adjustment scope":
            raise ValueError("Review RLUSD coverage before adding swaps")
        cell.update(
            basis="D-277: verified ALM swaps at par",
            source_paths=[
                "dec_rlusd.csv",
                sha256(Path(__file__).with_name("dec_rlusd.csv").read_bytes()).hexdigest(),
            ],
        )
        amounts[key, m] = result
    for key, m, result in loan_and_vault_yield():
        amounts[key, m] = result
        lines[key]["values"][m].update(
            basis="D122_position_change_less_principal_and_sweeps",
            source_paths=[SOURCE + "allocation_revenue.json#venue_months"],
        )
    for m, result in weth_yield():
        key = "investment.sparklend.weth"
        amounts[key, m] = result
        lines[key]["values"][m].update(
            basis="D133_WETH_supply_yield_at_close",
            source_paths=["dec_weth.json", SOURCE + m + "/bs_at.json"],
        )
    for m, spread in pyusd_spread(income).items():
        stage.push(changes, "statement.interest", m, spread, parents)
    for (key, m), value in amounts.items():
        cell = lines[key]["values"][m]
        if key.startswith("investment.amm."):
            split = cell["allocation_split"]
            sky = D(OBS["curve_sky"][m]) if key.endswith("curve.susds_usdt") else D(0)
            gross = value + sky
            if split["sky_share_basis"] == "not_applicable_empty_position" and (gross or sky):
                raise ValueError(f"{key} {m} unexpected nonempty position")
            split.update(
                gross_income_usd=str(gross),
                sky_income_usd=str(sky),
                prime_income_usd=str(value),
                rounding_delta_usd="0",
                sky_share=str(sky / gross if gross else 0),
            )
            cell["basis"] = "venue_change_net_of_inflows_and_settled_Sky_share"
        delta = value - D(lines[key]["values"][m]["value"])
        stage.push(changes, key, m, delta, parents)
    for (key, m), delta in changes.items():
        if key != "statement.interest":
            continue
        stage.cash_delta(cash, cf, "net-income", m, delta)
        escrow = changes.get(("investment.anchorage", m), D(0))
        stage.cash_delta(cash, cf, "allocation-yield-kept", m, escrow - delta)
        if escrow:
            stage.cash_delta(cash, cf, "allocation-changes", m, -escrow)
        for k, sign, at in stage.through(bs, m, ("current_earnings", 1)):
            stage.push(stocks, k, at, delta * sign, stock_parents)
    for obj, updates in [(income, changes), (bs, stocks), (cash, cf)]:
        stage.move(obj, updates, SOURCE + "allocation_revenue.json#venue_months (D-122)")


def otc(reports):
    balances = json.loads(Path(__file__).with_name("dec_otc.json").read_text())
    shifts = {m: D(sum(r["balances"].values())) / 10**6 for m, r in balances["months"].items()}
    shift_cash(reports, shifts, "ethereum:balanceOf:" + balances["wallet"])


def prior_share_payable(reports):
    """D-255. October 2025 Ethena share owed to Grove at January's close, cleared in February.

    It is owed to another Prime Agent, outside operating costs, so it sits in Other payables
    (D-212) on a row of its own, as on the Sheet. Expenses accrued, not yet paid keeps its label
    and holds the operating accrual only.
    """
    from settle.revenue.balance_sheet import stock as closing

    bs = reports["spark", "balance-sheet"]
    payment = OBS["grove_share"]
    if payment["month"] != "2026-02":
        raise ValueError("Check prior-year share settlement")
    lines = stage.by_id(bs)
    parent = lines["reward_advances"]
    if parent["label"] != "Other payables":
        raise ValueError("Check Spark's Other payables row")
    leaf = dict(
        id="other_payables.grove_share",
        label="Revenue share owed to Grove",
        parent=parent["id"],
        depth=parent["depth"] + 1,
        kind=None,
        components=[],
        aggregation="last",
        values={m: closing("0") for m in parent["values"]},
    )
    # Each month's nil is backed by the same closing snapshot as the issuer-reward rows beside it.
    sibling = lines[parent["components"][0]["id"]]
    for m, cell in leaf["values"].items():
        cell["source_refs"] = list(sibling["values"][m].get("source_refs", []))
    last_child = lines[parent["components"][-1]["id"]]
    bs["lines"].insert(bs["lines"].index(last_child) + 1, leaf)
    term = {"id": leaf["id"], "sign": 1}
    parent["components"].append(term)
    for cell in [*parent["values"].values(), parent.get("total") or {}]:
        if "components" in cell:
            cell["components"].append(dict(term))
    changes = {}
    source = "ethereum:" + payment["tx"]
    stage.push(changes, leaf["id"], "2026-01", D(payment["amount"]), stage.component_parents(bs))
    stage.move(bs, changes, source, aggregation="last")
    leaf["values"]["2026-01"]["basis"] = "unpaid_Grove_revenue_share_D255"
    leaf["total"] = dict(leaf["values"][stage.elapsed(bs)[-1]])


def bridge_closes(obs):
    """D-252. Roll cash-token sends less receipts, preserving the archived months."""
    running = D(obs["bridge_opening"])
    for n in range(1, 12):
        m = f"2026-{n:02}"
        legs = obs["bridge"][m]
        if not legs or set(legs) - {"USDS", "USDC", "USDT"}:
            raise ValueError(f"Check cash bridge scope for {m}")
        movement = -sum(map(D, legs.values()))
        if n <= 9:
            # The reference freezes its first nine months. March's archived
            # movement differs by one cent from today's rounded ledger.
            recorded = D(obs["bridge_archived_movements"][m])
            if abs(recorded - round(movement, 2)) > D("0.01"):
                raise ValueError(f"Archived cash bridge movement differs for {m}")
            movement = recorded
        running = round(running + movement, 2)
        yield m, running


def bridge_cash(reports):
    cf = reports["spark", "cash-flow"]
    cells = stage.by_id(cf)["cash-in-transit"]["values"]
    shifts = {}
    source = SOURCE + "alm_ledger_classified.json#check_bridge_legs_net_by_month_all_chains_done"
    for m, running in bridge_closes(OBS):
        cell = cells[m]
        matched = D(cell["value"] if cell["value"] is not None else cell["known_value"])
        shifts[m] = running - matched
        cell.update(
            quality="estimate",
            basis="D252_cumulative_cash_bridge_legs",
            reason="Net interchain cash sent less received. Individual messages may remain unmatched.",
            source_paths=[SOURCE + "reference/cash_in_transit_by_month.json", source],
        )
    stage.move(
        cf, {("cash-in-transit", m): v for m, v in shifts.items()}, source, aggregation="last"
    )
    shift_cash(reports, shifts, source)


def shift_cash(reports, shifts, source):
    bs = reports["spark", "balance-sheet"]
    cf = reports["spark", "cash-flow"]
    parents = stage.component_parents(bs)
    changes, stocks = {}, {}
    previous = D(0)
    for m, v in sorted(shifts.items()):
        stage.push(stocks, "cash", m, v, parents)
        for k in ["measured-cash", "closing-cash", "cumulative-gap"]:
            changes[k, m] = v
        changes["opening-cash", m] = previous
        for k in ["measured-change", "reconciliation-gap"]:
            changes[k, m] = v - previous
        previous = v
    # Carry the changed November close into the partial December opening only.
    changes["opening-cash", "2026-12"] = previous
    for key in ["measured-change", "reconciliation-gap"]:
        changes[key, "2026-12"] = -previous
    stage.move(cf, changes, source)
    stage.move(bs, stocks, source, aggregation="last")


def base_reward(reports):
    obs = json.loads(Path(__file__).with_name("dec_morpho.json").read_text())
    if not (
        obs["closing_ops"] - obs["opening_ops"] == obs["forwarded"] == obs["received"]
        and obs["opening_alm"] == obs["closing_alm"]
    ):
        raise ValueError("Check Base reward inventory")
    units = D(obs["received"]) / 10**18
    prices = obs["binance_MORPHOUSDT_1m_close"]
    received = units * D(prices["1793641920000"])
    held = units * D(prices["1796083140000"])
    income, cash, bs = (reports["spark", s] for s in ["income", "cash-flow", "balance-sheet"])
    key = "rewards.base_morpho"
    month = "2026-11"
    proof = sha256(json.dumps(obs, sort_keys=True).encode()).hexdigest()
    cell = dict(
        metric(
            received,
            basis="Base_ALM_claim_at_Binance_minute_close",
            source_paths=["accounting-reference:D-118", proof],
        ),
        recognition="receipt_in_kind",
        quality="supported",
    )
    cells = {
        m: cell if m == month else metric(reason="Outside November claim replay")
        for m in stage.elapsed(income)
    }
    total = dict(
        metric(reason="November claim only"),
        known_value=str(received),
        status="partial",
        recognition="receipt_in_kind",
        quality="estimate",
    )
    # The Sheet's row (accounting-reference 3f86bfc5, income statement, Allocation revenue).
    label = "MORPHO claimed by the ALM Proxies"
    income["lines"].append(dict(id=key, label=label, aggregation="leaf", values=cells, total=total))
    rows = income["statement_rows"]
    pos = next(i for i, r in enumerate(rows) if r["id"] == "rewards.issuer.usdg")
    rows.insert(pos + 1, dict(rows[pos], id=key, label=label, metric_id=key))
    changes, cf, stocks = {}, {}, {}
    parents = stage.component_parents(income)
    for k in ["statement.family.allocation_rewards", "statement.interest"]:
        stage.by_id(income)[k]["components"].append(dict(id=key, sign=1))
        stage.push(changes, k, month, received, parents)
    stage.push(changes, "gains.morpho", month, held - received, parents)
    for k, delta in [
        ("net-income", held),
        ("non-stable-gains", received - held),
        ("allocation-yield-kept", -received),
    ]:
        stage.cash_delta(cash, cf, k, month, delta)
    parents = stage.component_parents(bs)
    stage.push(stocks, "nonstable", month, held, parents)
    for k, sign, at in stage.through(bs, month, ("current_earnings", 1)):
        stage.push(stocks, k, at, held * sign, parents)
    for obj, updates in [(income, changes), (bs, stocks), (cash, cf)]:
        stage.move(obj, updates, "base:" + obs["receipt"] + " / " + obs["forward"])


def replay(reports):
    spark_cash(reports)
    income = reports["spark", "income"]
    costs = savings(income)
    payouts = expenses(income)
    losses = {m: -value for m, value in held_gains(income).items()}
    cash = reports["spark", "cash-flow"]
    balance = reports["spark", "balance-sheet"]
    user_inventory(balance)
    parents = stage.component_parents(balance)
    cash_changes, stocks = {}, {}
    for changes, reversal in [
        (losses, "non-stable-gains"),
        (costs, "interest-owed-to-users"),
        (payouts, "non-stable-transfers"),
    ]:
        for m, amount in changes.items():
            stage.cash_delta(cash, cash_changes, "net-income", m, -amount)
            stage.cash_delta(cash, cash_changes, reversal, m, amount)
            for key, sign, at in stage.through(balance, m, ("current_earnings", -1)):
                stage.push(stocks, key, at, sign * amount, parents)
    stage.move(cash, cash_changes, SOURCE + "D-007,D-132,D-133")
    stage.move(balance, stocks, SOURCE + "D-007,D-132,D-133")
    # Keep the bridge stock separate from the balances still in wallets.
    stock = stage.by_id(balance)["allocations.susds"]
    from settle.revenue.balance_sheet import stock as closing

    extra = dict(
        id="susds.in_transit",
        label="sUSDS in transit",
        aggregation="last",
        parent=stock["id"],
        depth=stock["depth"] + 1,
        kind=None,
        components=[],
        values={},
    )
    idx = balance["lines"].index(stage.by_id(balance)[stock["components"][-1]["id"]])
    balance["lines"].insert(idx + 1, extra)
    stock["components"].append({"id": extra["id"], "sign": 1})
    source = SOURCE + "reference/susds_in_transit_by_month.json"
    for m, original in stock["values"].items():
        if m > "2026-11":
            extra["values"][m] = closing(reason="No bridge replay for this period")
            continue
        record = DATA["transit"].get(m)
        legs = record["legs_open_at_the_month_end"] if record else []
        extra["values"][m] = dict(
            closing(str(transit(record)) if record else "0"),
            basis="outbound_susds_shares_at_month_end_rate",
            source_paths=[source] + [r["tx"] for r in legs],
            source_refs=original["source_refs"],
        )
    touched = stage.recompute(balance, {extra["id"]}, stage.combine_stocks)
    stage.close_totals(balance, touched | {extra["id"]})


def sheet_payables(reports):
    """Stablecoin incentives (D-145) and launch liquidity (D-148) outside Expenses booked and Expenses
    paid, as on the Sheet (cash flow rows 16 and 17); cash_flow/build.py does the same for live builds.
    Equal and opposite moves: Change in payables, operating cash and the gap do not move."""
    income, cash = reports["spark", "income"], reports["spark", "cash-flow"]
    snapshot = {r["id"]: r for r in income["shared_expense_input"]["snapshot"]["lines"]}
    incentives = snapshot["expenses.stablecoin"]["values"]
    launch = stage.by_id(income).get("expenses.launch_liquidity")
    changes = {}
    for m in stage.elapsed(cash):
        outside = D(incentives[m]) if incentives.get(m) is not None else D(0)
        if launch:
            cell = launch["values"][m]
            known = cell.get("value") if cell.get("value") is not None else cell.get("known_value")
            outside += D(known) if known is not None else D(0)
        if outside:
            stage.cash_delta(cash, changes, "expenses-booked", m, -outside)
            stage.cash_delta(cash, changes, "expenses-paid", m, outside)
    stage.move(cash, changes, "accounting-reference:D-145,D-148 (outside Expenses booked and paid)")


def sky_direct_legs(record):
    """Spark's own deposits into (negative) and withdrawals from (positive) the Sky-direct legs, net: the
    Sheet's designated venue lines, less the USDT swapped for sUSDS through the Curve pool, which stays an
    allocation (accounting-reference assemble_statements.py, SDLIQ)."""
    return sum(
        (D(received) - D(paid) for key, (received, paid) in record["venues"].items()
         if key.startswith("SD ") and "swapped for sUSDS" not in key),
        D(0),
    )


def sheet_sky_direct(reports):
    """Spark's Sky-direct legs netted in Net change in USDS drawn, as on the Sheet (cash flow rows 21 and
    26; D-043, D-172): out of Net change in allocations and Cash deployed on behalf of Sky, which falls to
    nil; cash_flow/build.py does the same for live builds. Investing falls and financing rises by the
    same amount: net cash and the gap do not move."""
    cash = reports["spark", "cash-flow"]
    cf = stage.by_id(cash)
    changes = {}
    for m, record in DATA["spark_cash"].items():
        cell = cf["sky-direct-deployments"]["values"][m]
        ours = D(cell["value"] if cell["value"] is not None else cell["known_value"] or 0)
        legs = sky_direct_legs(record)
        stage.cash_delta(cash, changes, "allocation-changes", m, ours - legs)
        stage.cash_delta(cash, changes, "sky-direct-deployments", m, -ours)
        stage.cash_delta(cash, changes, "usds-drawn", m, legs)
        changes["gross-allocation-cash", m] = ours - legs
    stage.move(cash, changes, SOURCE + "net_change_in_allocations.json (D-043, D-172)")


# The Sheet's labels (accounting-reference 3f86bfc5, Spark income statement) for rows the retained
# statements name differently. Labels only: ids and figures stay.
SHEET_LABELS = {
    "investment.susds.transit": "sUSDS in transit between ALM Proxies",
    "allocation.anchorage": "Anchorage",
}


def sheet_labels(reports):
    income = reports["spark", "income"]
    lines = stage.by_id(income)
    for row in income["statement_rows"]:
        if row["id"] in SHEET_LABELS:
            row["label"] = SHEET_LABELS[row["id"]]
            if row["id"] in lines:
                lines[row["id"]]["label"] = SHEET_LABELS[row["id"]]
    # The issuer-reward rows as on the Sheet: conversion results inside RLUSD and PYUSD, and no
    # group row repeating them (financial_spark_review.sheet_token_rows, shared with live builds).
    from settle.revenue.financial_spark_review import sheet_token_rows

    sheet_token_rows(income)


def amend(docs):
    reports = {("spark", k): v for k, v in docs.items()}
    replay(reports)
    spark_positions(reports, anchorage=True)
    otc(reports)
    prior_share_payable(reports)
    bridge_cash(reports)
    base_reward(reports)
    sheet_payables(reports)
    sheet_sky_direct(reports)
    sheet_labels(reports)


if __name__ == "__main__":
    from scripts.dec_release import stage_prime

    # Replay from BASE: the current statements already carry these amendments.
    stage_prime("spark", BASE, amend, argv[1], replay_from=PREDECESSOR)
