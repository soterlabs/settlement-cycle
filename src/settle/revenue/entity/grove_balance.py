"""Grove closing balance rows beyond cash, allocation venues and Sky debt.

The approved January–September Grove balance sheet carried these rows from the
accounting reference. From October they come from the sources below, under the
same row IDs so the annual projection keeps one layout:

* cash by wallet group: the month's own closing cash reads;
* JTRSY Basin (E41): the pocket's USDS weighted by the Diamond ALM's Basin
  shares at the closing block (the PRD "Grove Basin idle USDS" method);
* AUSD in transit: reviewed issuer subscriptions paid by the cutoff and
  delivered after it;
* receivable from / payable to Sky: executed MSC cycles only (an approved
  cycle that has not executed stays unavailable);
* non-stable assets: reviewed closing holdings and prices;
* other assets: the Foundation's Arrakis vault USDC leg at par, plus reviewed
  refundable deposits outstanding at the cutoff;
* expenses accrued, not yet paid: prior closing + operating expenses booked
  − operating expenses paid (D-215);
* rows the reviewed schedule records as nil for Grove.
"""

import json
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from importlib.resources import files

from ..verification import digest
from .project import combine, known, signed

SCHEDULE = "grove-balance-2026.v1.json"


def schedule():
    data = json.loads(files(__package__).joinpath(SCHEDULE).read_text())
    if data.get("schema_version") != "grove-balance-schedule.v1" or data.get("prime") != "grove":
        raise ValueError("Grove balance schedule scope differs")
    groups = [g["id"] for g in data["cash_groups"]]
    if groups != [str(i) for i in range(len(groups))] or data["cash_groups"][-1].get("wallets"):
        raise ValueError("Grove cash groups need sequential IDs and a final catch-all group")
    return data


def _word(contract, signature, block, argument=b""):
    from ...domain.primes import Address, Chain
    from ...extract._keccak import keccak256
    from ...extract.rpc import eth_call

    data = "0x" + keccak256(signature.encode())[:4].hex() + argument.hex()
    return eth_call(Chain.ETHEREUM, Address.from_str(contract), data, block)


def collect(config, cutoff, evidence):
    """Closing-block reads for the Basin share and the Arrakis vault."""
    from ...domain.primes import Address
    from ...extract.basin import idle_usds

    plan = schedule()
    block = evidence["chains"]["ethereum"]["pins"]["closing"]["block"]
    result = dict(cutoff=str(cutoff), block=block)
    basin = plan["basin"]
    try:
        read = idle_usds(
            Address.from_str(basin["basin"]), Address.from_str(basin["holder"]), block
        )
        result["basin"] = dict(status="available", **read)
    except Exception as exc:
        result["basin"] = dict(status="unavailable", error_type=type(exc).__name__)
    vault = plan["arrakis"]
    try:
        tokens = [
            "0x" + _word(vault["vault"], name, block)[-40:] for name in ("token0()", "token1()")
        ]
        raw = _word(vault["vault"], "totalUnderlying()", block)
        if len(raw) != 130:
            raise ValueError("Invalid Arrakis totalUnderlying response")
        result["arrakis"] = dict(
            status="available",
            tokens=tokens,
            underlying=[str(int(raw[2:66], 16)), str(int(raw[66:130], 16))],
        )
    except Exception as exc:
        result["arrakis"] = dict(status="unavailable", error_type=type(exc).__name__)
    return result


def _basin(fact, stock, plan):
    """Diamond ALM's share of the Basin pocket's USDS."""
    basin = plan["basin"]
    read = (fact or {}).get("basin", {})
    pocket = basin["pocket"]
    if read.get("status") != "available" or stock is None or stock.get("status") != "available":
        return known(
            reason="Basin ownership read unavailable at the closing block",
            recognition="closing_balance",
        )
    if read["pocket"].lower() != pocket or pocket not in read["balances"]:
        return known(
            reason="Basin pocket differs from the reviewed holder", recognition="closing_balance"
        )
    amount = int(read["balances"][pocket])
    if abs(Decimal(amount) / Decimal(10**18) - Decimal(stock["value"])) > Decimal("0.01"):
        return known(
            reason="Basin pocket balance differs from the closing stock",
            recognition="closing_balance",
        )
    value = Decimal(amount * int(read["shares"])) / Decimal(int(read["total_shares"]) * 10**18)
    cell = known(
        value,
        recognition="closing_balance",
        refs=[*stock.get("source_paths", []), "basin:" + basin["basin"] + ":" + str(fact["block"])],
    )
    cell["basis"] = "basin_share_weighted_pocket_usds"
    cell["closing_evidence"] = dict(
        gross=deepcopy(stock), shares=read["shares"], total_shares=read["total_shares"]
    )
    return cell


def _arrakis(fact, plan):
    vault = plan["arrakis"]
    read = (fact or {}).get("arrakis", {})
    if read.get("status") != "available" or vault["token"] not in read["tokens"]:
        return known(reason="Arrakis vault read unavailable", recognition="closing_balance")
    units = int(read["underlying"][read["tokens"].index(vault["token"])])
    cell = known(
        Decimal(units) / Decimal(10 ** vault["decimals"]),
        recognition="closing_balance",
        refs=["arrakis:" + vault["vault"] + ":" + str(fact["block"])],
    )
    cell["basis"] = "arrakis_vault_stable_leg_at_par"
    return cell


def _own_pool(fact, plan, cutoff):
    """GROVE traded through Grove's own pool, net: equity, not income (D-305)."""
    pool = plan["arrakis"]["own_pool"]
    if str(cutoff)[:7] < pool["since"]:
        return known("0", recognition="closing_balance", refs=[pool["decision"]])
    held = _arrakis(fact, plan)
    if held["status"] != "available":
        return held
    cell = combine([held, known("-" + pool["put_in"], refs=[pool["decision"]])])
    cell.pop("components", None)
    cell.pop("missing_components", None)
    cell["recognition"] = "closing_balance"
    cell["basis"] = "own_pool_usdc_less_put_in"
    return cell


def _desk(plan, cutoff, ref):
    """What FalconX holds for Grove, at cost, while it holds it (D-307)."""
    desk = plan["desk"]
    month = str(cutoff)[:7]
    held = [
        item
        for item in desk["items"]
        if item["from"] <= month and (not item.get("until") or month < item["until"])
    ]
    if not held:
        return None
    return known(
        sum((Decimal(item["amount"]) for item in held), Decimal(0)),
        recognition="closing_balance",
        refs=[SCHEDULE + "#" + ref, desk["decision"]],
    )


def _cash_groups(evidence, config, plan, measured):
    from .build import balance_cells
    from .cash_valuations import verified as verified_cash_values

    members = {
        (ch, wallet.lower()): g["id"]
        for g in plan["cash_groups"]
        for ch, wallets in g.get("wallets", {}).items()
        for wallet in wallets
    }
    catch_all = plan["cash_groups"][-1]["id"]
    cells = {g["id"]: [] for g in plan["cash_groups"]}
    for ch, owner, cell in balance_cells(
        evidence, config, verified_cash_values(evidence), "closing"
    ):
        cells[members.get((ch, owner.lower()), catch_all)].append(cell)
    result = {}
    for gid, group in cells.items():
        cell = combine(group) if group else known("0", recognition="closing_balance")
        cell.pop("components", None)
        cell.pop("missing_components", None)
        cell["recognition"] = "closing_balance"
        if measured.get("status") != "available" and cell["status"] == "available":
            # Missing chain coverage can belong to any wallet group.
            cell.update(
                known_value=cell["value"], value=None, status="partial", reason=measured["reason"]
            )
        result[gid] = cell
    return result


def _settlement(plan, cutoff, leg):
    month = str(cutoff)[:7]
    record = next((r for r in plan["sky_settlements"] if r["earned_month"] == month), None)
    if record is None:
        return known(
            reason="No approved MSC cycle for this earning month",
            recognition="closing_balance",
        )
    refs = [record["source"], "msc-cycle:" + str(record["cycle"])]
    if record["executed_on"] is None:
        # Approved figures awaiting the spell (D-018): a reporting accrual only.
        # When the cycle executes, record executed_on; the amounts must not move.
        if record.get("review") != "approved_pending_execution":
            raise ValueError("An unexecuted MSC cycle needs an approved pending review")
        basis = "approved_msc_cycle_pending_execution"
        refs.append(record["approval"])
    elif record["executed_on"] <= str(cutoff):
        raise ValueError("An executed MSC cycle cannot remain open at the cutoff")
    else:
        basis = "executed_msc_cycle_for_earning_month"
    cell = known(record[leg], recognition="closing_balance", refs=refs)
    cell["basis"] = basis
    return cell


def _nonstable(plan, cutoff):
    month = plan["nonstable"].get(str(cutoff)[:7])
    if month is None:
        return known(
            reason="Non-stable holdings not inventoried for this month",
            recognition="closing_balance",
        )
    value = sum((Decimal(usd) for _, usd in month["holdings"].values()), Decimal(0))
    cell = known(value, recognition="closing_balance", quality="estimate", refs=[month["source"]])
    cell["basis"] = "reviewed_closing_holdings_at_pinned_prices"
    return cell


def _deposits(config, cutoff):
    terms = []
    for facility in config.get("distribution_facility_cash", {}).values():
        for event, movement in facility["movements"].items():
            if (
                movement["kind"] == "deposit"
                and movement["date"] <= str(cutoff) < movement["refunded_by"]
            ):
                terms.append(
                    known(
                        movement["amount"],
                        recognition="closing_balance",
                        refs=[event, facility["source"]],
                    )
                )
    return terms


def _in_transit(plan, cutoff, venue):
    return [
        known(item["amount"], recognition="closing_balance", refs=[item["tx"], item["source"]])
        for item in plan["in_transit"]
        if item["venue"] == venue and item["sent"] <= str(cutoff) < item["received"]
    ]


def _accrued_expenses(plan, cutoff, expense, cash, prior):
    anchor = plan["expenses_accrued"]
    month = str(cutoff)[:7]
    prior_month = date(cutoff.year, cutoff.month - 1, 1).isoformat()[:7]
    if prior_month == anchor["as_of"][:7]:
        opening = known(
            anchor["value"], recognition="closing_balance", refs=[anchor["source"]]
        )
    elif prior and prior.get("cutoff", "")[:7] == prior_month and prior.get("metric"):
        opening = deepcopy(prior["metric"])
        opening["source_paths"] = sorted({*opening.get("source_paths", []), prior["revision"]})
    else:
        opening = known(
            reason="Prior month's accrued expenses unavailable", recognition="closing_balance"
        )
    lines = {r["id"]: r for r in (expense or {}).get("lines", [])}
    booked = lines.get("expenses.operating", {}).get("values", {}).get(month)
    booked = (
        known(booked, quality="estimate", refs=[expense["id"]])
        if booked is not None
        else known(reason="Operating expenses not booked for this month")
    )
    paid = next(r["metric"] for r in cash if r["id"] == "expenses-paid")
    cell = combine([opening, booked, paid])
    cell.pop("components", None)
    cell.pop("missing_components", None)
    cell["recognition"] = "closing_balance"
    cell["basis"] = "prior_accrual_plus_booked_operating_less_paid"
    return cell


def _insert(rows, before, new):
    index = next(i for i, r in enumerate(rows) if r["id"] == before)
    rows[index:index] = new


def rows(balance, cutoff, config, evidence, cash, expense, stocks, fact, prior=None):
    from .build import row

    plan = schedule()
    result = deepcopy(balance)
    indexed = {r["id"]: r for r in result}
    ref = digest(plan)

    if str(cutoff)[:7] < plan["effective_from"]:
        return result

    def nil(key):
        if not plan["nil"].get(key):
            raise ValueError("Nil Grove balance lacks a reviewed rationale")
        cell = known("0", recognition="closing_balance", refs=[SCHEDULE + "#" + ref])
        cell["basis"] = "reviewed_nil_balance"
        return cell

    # Cash by wallet group: children of the measured closing cash, which keeps
    # its own coverage status.
    groups = _cash_groups(
        evidence, config, plan, indexed["assets.cash"]["metric"]
    )
    _insert(
        result,
        "assets.allocations",
        [
            row(
                "reference.balance.cash." + g["id"],
                g["label"],
                groups[g["id"]],
                parent="assets.cash",
                depth=2,
                aggregation="last",
            )
            for g in plan["cash_groups"]
        ],
    )
    # Allocation venue adjustments.
    basin = "assets.venue." + plan["basin"]["venue"]
    if basin in indexed:
        indexed[basin]["metric"] = _basin(fact, (stocks or {}).get(plan["basin"]["venue"]), plan)
    for vid in {item["venue"] for item in plan["in_transit"]}:
        transit = _in_transit(plan, cutoff, vid)
        key = "assets.venue." + vid
        if transit and key in indexed:
            cell = combine([indexed[key]["metric"], *transit])
            cell.pop("components", None)
            cell.pop("missing_components", None)
            cell["recognition"] = "closing_balance"
            indexed[key]["metric"] = cell
    # Receivables, non-stable and other assets.
    receivables = [
        ("reference.balance.ar.sky", "Receivable from Sky", _settlement(plan, cutoff, "receivable")),
        ("reference.balance.ar.loans", "Accrued interest on loans", nil("ar.loans")),
        ("reference.balance.ar.rewards", "Rewards receivable", nil("ar.rewards")),
        ("reference.balance.ar.other", "Other receivables", _desk(plan, cutoff, ref) or nil("ar.other")),
    ]
    other = combine([_arrakis(fact, plan), *_deposits(config, cutoff)])
    other.pop("components", None)
    other.pop("missing_components", None)
    other["recognition"] = "closing_balance"
    _insert(
        result,
        "assets.other",
        [
            row("assets.receivables", "Accounts receivable", aggregation="last", depth=1),
            *[
                row(k, label, cell, parent="assets.receivables", depth=2, aggregation="last")
                for k, label, cell in receivables
            ],
            row(
                "assets.nonstable",
                "Non-stable assets",
                _nonstable(plan, cutoff),
                aggregation="last",
                depth=1,
            ),
        ],
    )
    _insert(
        result,
        "assets.total",
        [
            row(
                "reference.balance.oa.eq",
                "Equity investments",
                nil("oa.eq"),
                parent="assets.other",
                depth=2,
                aggregation="last",
            ),
            row(
                "reference.balance.oa.other",
                "Other",
                other,
                parent="assets.other",
                depth=2,
                aggregation="last",
            ),
        ],
    )
    # Liabilities.
    _insert(
        result,
        "liabilities.other",
        [
            row(
                "liabilities.deposits",
                "Deposits",
                nil("deposits"),
                aggregation="last",
                depth=1,
            ),
            row("liabilities.payables", "Accounts payable", aggregation="last", depth=1),
            row(
                "reference.balance.ap.sky",
                "Payable to Sky",
                _settlement(plan, cutoff, "payable"),
                parent="liabilities.payables",
                depth=2,
                aggregation="last",
            ),
            row(
                "reference.balance.ap.exp",
                "Expenses accrued, not yet paid",
                _accrued_expenses(plan, cutoff, expense, cash, prior),
                parent="liabilities.payables",
                depth=2,
                aggregation="last",
            ),
        ],
    )
    indexed = {r["id"]: r for r in result}
    indexed["liabilities.other"]["metric"] = nil("liabilities.other")
    # Equity rows the reference splits out.
    _insert(
        result,
        "equity.retained",
        [
            row(
                "reference.balance.cc.sky",
                "Contributions from Sky",
                deepcopy(indexed["equity.capital"]["metric"]),
                parent="equity.capital",
                depth=2,
                aggregation="last",
            ),
            row(
                "equity.opening",
                "Prime Opening Balance",
                nil("equity.opening"),
                aggregation="last",
                depth=1,
            ),
            row(
                "equity.offchain",
                "Funds from off-chain accounts",
                nil("equity.offchain"),
                aggregation="last",
                depth=1,
            ),
            row(
                "equity.buybacks",
                "Token buybacks, at cost",
                aggregation="last",
                depth=1,
            ),
            row(
                "equity.buybacks.own_pool",
                plan["arrakis"]["own_pool"]["label"],
                _own_pool(fact, plan, cutoff),
                parent="equity.buybacks",
                depth=2,
                aggregation="last",
            ),
        ],
    )
    indexed = {r["id"]: r for r in result}
    structure = {
        "assets.receivables": [(k, 1) for k, _, _ in receivables],
        "assets.other": [("reference.balance.oa.eq", 1), ("reference.balance.oa.other", 1)],
        "assets.total": [
            ("assets.cash", 1),
            ("assets.allocations", 1),
            ("assets.receivables", 1),
            ("assets.nonstable", 1),
            ("assets.other", 1),
        ],
        "liabilities.payables": [("reference.balance.ap.sky", 1), ("reference.balance.ap.exp", 1)],
        "liabilities.total": [
            ("liabilities.sky", 1),
            ("liabilities.deposits", 1),
            ("liabilities.payables", 1),
            ("liabilities.other", 1),
        ],
    }
    structure["equity.buybacks"] = [("equity.buybacks.own_pool", 1)]
    equity = [c["id"] for c in indexed["equity.total"]["components"]]
    structure["equity.total"] = [
        (k, 1)
        for k in [
            *equity,
            "equity.opening",
            "equity.offchain",
            "equity.buybacks",
        ]
    ]
    for key, terms in structure.items():
        indexed[key]["components"] = [dict(id=k, sign=s) for k, s in terms]
    # Re-sum every subtotal in statement order (children precede parents).
    for r in result:
        if r.get("components"):
            values = {v["id"]: v["metric"] for v in result}
            cell = combine([signed(values[c["id"]], c["sign"]) for c in r["components"]])
            r["metric"] = cell
    return result


def prior(conn, cutoff):
    """The previous month's latest stored accrued-expense closing, if any.

    Only documents that carry the accrued-expense row count: a later document
    built without the native balance rows must not reset the roll-forward.
    """
    from psycopg.rows import dict_row

    end = date(cutoff.year, cutoff.month, 1) - timedelta(days=1)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT revision_id, document, document_hash FROM reporting_entity_months"
            " WHERE prime='grove' AND cutoff=%s"
            " AND document->'balance' @> '[{\"id\": \"reference.balance.ap.exp\"}]'::jsonb"
            " ORDER BY publication_order DESC LIMIT 1",
            (end,),
        )
        item = cur.fetchone()
    if not item or digest(item["document"]) != item["document_hash"]:
        return None
    cell = next(
        (r["metric"] for r in item["document"]["balance"] if r["id"] == "reference.balance.ap.exp"),
        None,
    )
    return dict(revision=item["revision_id"], cutoff=item["document"]["cutoff"], metric=cell)
