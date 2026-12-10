"""Approved accounting-reference publications, pinned independently of MSC sources.

The reference supplies real historical statements, not dashboard filler figures.
Only completed months in its declared window may replace a publication. Later
months keep their event-backed sources; no reference number is extrapolated.
"""

import calendar
import hashlib
import json
import re
from copy import deepcopy
from datetime import date
from decimal import Decimal
from importlib.resources import files

from ..cash_flow.model import amount
from ..verification import digest
from .project import combine, inactive, known, signed, validate_month

KINDS = {"income": "income_statement", "cash": "cash_flow", "balance": "balance_sheet"}
INCOME_IDS = {
    "L0": "revenue",
    "L1": "statement.demand",
    "L1a": "demand.distribution_rewards",
    "L1b": "demand.agent_rate",
    "L1c": "demand.gar",
    "L3": "revenue.curator_fees",
    "L4": "revenue.other_rewards",
    "L5": "statement.gains",
    "L6": "statement.noninterest_income",
    "L7": "statement.investment_income",
    "L8": "statement.cost_of_capital",
    "L8a": "funding.sky.net",
    "L8b": "funding.savings",
    "L9": "statement.net_interest_income",
    "L10": "statement.net_revenue",
    "L11": "expenses",
    "L12": "expenses.operating",
    "L12.0": "expenses.compensation",
    "L12.1": "expenses.external_services",
    "L12.2": "expenses.technology",
    "L12.3": "expenses.marketing",
    "L12.4": "expenses.other_operating",
    "L12.5": "expenses.bug_bounties",
    "L13": "expenses.incentives",
    "L13a": "expenses.prime_token",
    "L13b": "expenses.stablecoin",
    "L14": "expenses.distribution",
    "L15": "expenses.other",
    "L15a": "expenses.licence",
    "L15b": "expenses.custody",
    "L15c": "expenses.liquidity",
    "L16": "expenses.total",
    "L17": "statement.net_income",
    "L7.O1": "investment.sparklend.usds",
    "L7.V1": "investment.maple_syrup_usdc",
}
# Stable identities let the historical full-entity reference and later native
# sources populate one economic row, without duplicate venue/family totals.
INCOME_IDS.update({
    "L7.E1": "investment.aave.horizon_rlusd", "L7.E2": "investment.aave.horizon_usdc",
    "L7.E3": "investment.aave.eth_rlusd", "L7.E4": "investment.morpho.grove_usdc",
    "L7.E5": "investment.morpho.grove_usdc_high_yield", "L7.E6": "investment.morpho.grove_ausd",
    "L7.E7": "investment.rwa.stac", "L7.E8": "investment.rwa.jaaa",
    "L7.E19": "investment.morpho.grove_base_usdc_high_yield",
    "L7.E23": "investment.morpho.grove_base_prime_usdc", "L7.E24": "investment.morpho.grove_pyusd",
    "L7.E25": "investment.morpho.grove_monad_ausd", "L7.E37": "investment.maple_syrup_usdc",
    "L7.E21": "investment.offchain.gaclo", "L7.E42": "investment.offchain.warehouse",
})

CASH_IDS = dict(
    zip(
        [
            "c3",
            "r4",
            "r5",
            "r6",
            "r7",
            "r8",
            "r9",
            "r10",
            "r11",
            "r12",
            "r13",
            "r14",
            "r15",
            "r16",
            "r17",
            "r18",
            "r19",
            "c20",
            "r21",
            "r22",
            "r23",
            "c25",
            "r26",
            "r27",
            "r28",
            "r28a",
            "r29",
            "r30",
            "r32",
            "k35",
            "k37",
            "k38",
        ],
        [
            "operating",
            "net-income",
            "non-cash",
            "token-incentives",
            "non-stable-gains",
            "non-stable-transfers",
            "other-non-cash",
            "receivables",
            "earned-not-received",
            "sky-allocation-receipts",
            "sky-demand-receipts",
            "external-receipts",
            "payables",
            "expenses-booked",
            "expenses-paid",
            "partner-share",
            "net-operating",
            "investing",
            "allocation-changes",
            "investments",
            "net-investing",
            "financing",
            "usds-drawn",
            "deposits",
            "sky-contributions",
            "offchain-funds",
            "buybacks",
            "net-financing",
            "net-cash-change",
            "opening-cash",
            "measured-cash",
            "reconciliation-gap",
        ],
        strict=True,
    )
)
CASH_IDS.update({"r9a": "allocation-yield-kept", "r18a": "sky-settlement-noncash", "r14a": "partner-share-receivable"})

BALANCE_IDS = {
    "A": "assets",
    "cash": "assets.cash",
    "alloc": "assets.allocations",
    "ar": "assets.receivables",
    "ns": "assets.nonstable",
    "oa": "assets.other",
    "ta": "assets.total",
    "L": "liabilities",
    "debt": "liabilities.sky",
    "dep": "liabilities.deposits",
    "ap": "liabilities.payables",
    "ol": "liabilities.other",
    "tl": "liabilities.total",
    "E": "equity",
    "cc": "equity.capital",
    "pta": "equity.token_awards",
    "pob": "equity.opening",
    "offch": "equity.offchain",
    "re": "equity.retained",
    "tb": "equity.buybacks",
    "te": "equity.total",
    "tle": "liabilities_equity.total",
    "k1": "balance-gap",
}


def identifier(kind, key):
    if kind == "balance" and key.startswith("al.") and ".fam." not in key:
        return "assets.venue." + key[3:]
    return {"income": INCOME_IDS, "cash": CASH_IDS, "balance": BALANCE_IDS}[kind].get(
        key,
        "reference." + kind + "." + key,
    )


def load(config):
    source = config.get("accounting_reference")
    if not source:
        return None
    if (
        source["repository"] != "soterlabs/accounting-reference"
        or not re.fullmatch(
            r"[0-9a-f]{40}",
            source["commit"],
        )
        or source["artifact"] != f"Build/raw/{config['prime']}/statements_by_month.json"
    ):
        raise ValueError("Accounting reference scope differs")
    raw = files(__package__).joinpath(source["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != source["sha256"]:
        raise ValueError("Accounting reference artifact hash differs")
    result = json.loads(raw, parse_float=Decimal)
    if any(
        not result[key]["title"].startswith(config["prime"].capitalize() + " ")
        for key in KINDS.values()
    ):
        raise ValueError("Accounting reference prime differs")
    periods = result["income_statement"]["periods"]
    if source["through"] != max(periods) or source["first_month"] != min(periods):
        raise ValueError("Accounting reference coverage differs")
    return result


def eligible(config, cutoff):
    source = config.get("accounting_reference")
    return bool(
        source
        and (
            str(cutoff)[:7] < source["first_month"]
            or cutoff.day == calendar.monthrange(cutoff.year, cutoff.month)[1]
        )
        and str(cutoff)[:7] <= source["through"]
    )


def terms(formula):
    if formula.startswith("sum:"):
        return [(key, 1) for key in formula[4:].split(",")]
    if formula.startswith("expr:") and re.fullmatch(
        r"[+-]?\{[^{}]+\}(?:[+-]\{[^{}]+\})*", formula[5:]
    ):
        return [
            (key, -1 if sign == "-" else 1)
            for sign, key in re.findall(r"([+-]?)\{([^{}]+)\}", formula[5:])
        ]
    if formula.startswith("xtab:"):
        return [(formula[5:], 1)]
    raise ValueError("Unsupported accounting reference formula")


def direct_dr_schedule(config):
    policy = config.get("accounting_reference", {}).get("direct_dr_accrual")
    if not policy:
        return None
    if config["prime"] != "skybase":
        raise ValueError("Direct DR override is reviewed for Skybase only")
    raw = files(__package__).joinpath(policy["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != policy["sha256"]:
        raise ValueError("Direct DR earning schedule hash differs")
    schedule = json.loads(raw, parse_float=Decimal)
    earning = schedule["sky_core_places_it"]
    if (
        schedule["source_commit"] != config["accounting_reference"]["commit"]
        or schedule["source_artifact"] != "Build/raw/skybase/settlements.json"
        or schedule["child"] != "L1a"
        or schedule["month_received"] != "2026-03"
        or schedule["quality"] != "estimate"
        or any(
            not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", m) or Decimal(str(v)) < 0
            for m, v in earning.items()
        )
        or sum((Decimal(str(v)) for v in earning.values()), Decimal(0))
        != Decimal(str(schedule["amount"]))
    ):
        raise ValueError("Direct DR earning schedule does not conserve the payment")
    return schedule


def recognition(config, family, key, month):
    if family == "balance":
        return "closing_balance"
    if family == "cash":
        return "accrual" if key in {"r9a", "r11", "r16", "r18a"} else "remeasurement" if key == "r7" else "receipt"
    if key == "L5":
        return "remeasurement"
    if config["prime"] == "grove" and family == "income":
        if key in {"L7.E21", "L7.E42"}:
            return "receipt"
        if key.startswith("L7.E"):
            return "investment_return"
    if key == "L13b":
        return "receipt"
    if (
        config["prime"] == "skybase"
        and key == "L1a"
        and month == "2026-03"
        and not config["accounting_reference"].get("direct_dr_accrual")
    ):
        return "mixed_management_components"  # Earned DR plus the D-150 direct-payment true-up.
    if key == "L1c" and config.get("direct_gar") and month >= config["direct_gar"]["from"]:
        return (
            "accrual"
            if config["accounting_reference"].get("gar_recognition") == "earned"
            else "receipt"
        )
    return "accrual"


def frame(config, cutoff, kind, *, apply_review=True):
    from .reference_adjustments import apply as apply_adjustments

    model = load(config)
    if apply_review:
        apply_adjustments(model, config["prime"])
    month = str(cutoff)[:7]
    source = config["accounting_reference"]
    first = model[KINDS[kind]]["periods"][0]
    inactive_period = month < first
    if kind == "balance":
        y, m = map(int, first.split("-"))
        inactive_period = cutoff < date(y, m, calendar.monthrange(y, m)[1])
    by_kind = {k: {r["id"]: r for r in model[v]["rows"] if r.get("id")} for k, v in KINDS.items()}
    memo = {}
    visiting = set()
    dr = direct_dr_schedule(config)

    def dr_delta(period):
        if not dr:
            return Decimal(0)
        return Decimal(str(dr["sky_core_places_it"].get(period, 0))) - (
            Decimal(str(dr["amount"])) if period == dr["month_received"] else Decimal(0)
        )

    def dr_carried(period):
        if not dr:
            return Decimal(0)
        return sum(
            (Decimal(str(v)) for m, v in dr["sky_core_places_it"].items() if m <= period),
            Decimal(0),
        ) - (Decimal(str(dr["amount"])) if dr["month_received"] <= period else Decimal(0))

    def gar_delta(period):
        if (
            source.get("gar_recognition") != "earned"
            or not config.get("direct_gar")
            or period < config["direct_gar"]["from"]
        ):
            return Decimal(0)
        observed = config.get("gar_sources", {}).get(period)
        original = by_kind["income"]["L1c"].get("values", {}).get(period)
        if not observed or original is None:
            raise ValueError("Earned-month GAR override requires both approved sources")
        return Decimal(observed["value"]) - Decimal(str(original))

    def cell(family, key):
        identity = (family, key)
        if identity in memo:
            return deepcopy(memo[identity])
        if identity in visiting:
            raise ValueError("Cyclic accounting reference formula")
        visiting.add(identity)
        spec = by_kind[family].get(key)
        if not spec and family != "income":
            visiting.remove(identity)
            return cell("income", key)
        if not spec:
            raise ValueError("Accounting reference formula names absent row")
        refs = [
            f"https://github.com/{source['repository']}/blob/{source['commit']}/{source['artifact']}#{KINDS[family]}/{key}/{month}",
            source["sha256"],
            *spec.get("sources", []),
        ]
        if inactive_period:
            result = inactive("Before the accounting reference's first reporting month")
        elif spec.get("formula"):
            parts = [signed(cell(family, k), sign) for k, sign in terms(spec["formula"])]
            result = combine(parts)
            methods = {c["recognition"] for c in parts if amount(c) not in (None, Decimal(0))}
            if len(methods) == 1:
                result["recognition"] = methods.pop()
        else:
            value = spec.get("values", {}).get(month)
            if isinstance(value, (int, float, Decimal)):
                value = Decimal(str(value))
                if family == "income" and key == "L1c":
                    value += gar_delta(month)
                elif family == "income" and key == "L1a":
                    value += dr_delta(month)
                elif family == "cash" and key == "r11":
                    value -= gar_delta(month) + dr_delta(month)
                elif family == "balance" and key in {"ar.sky", "re"}:
                    value += sum(
                        (gar_delta(p) for p in model["income_statement"]["periods"] if p <= month),
                        Decimal(0),
                    ) + dr_carried(month)
            result = known(
                Decimal(str(value)).quantize(Decimal(".01"))
                if isinstance(value, (int, float, Decimal))
                else None,
                quality="estimate"
                if spec.get("status", {}).get(month) == "estimate"
                else "supported",
                recognition=recognition(config, family, key, month),
                reason=spec.get("note") or "Accounting reference does not supply this cell",
                refs=refs,
            )
        dr_override = dr and (
            (family == "income" and key == "L1a" and dr_delta(month) != 0)
            or (family == "cash" and key == "r11" and dr_delta(month) != 0)
            or (family == "balance" and key in {"ar.sky", "re"} and dr_carried(month) != 0)
        )
        if dr_override and not inactive_period:
            result["quality"] = "estimate"
            refs.extend([source["direct_dr_accrual"]["sha256"], dr["source_sha256"]])
        result["basis"] = "approved_accounting_reference"
        override = source.get("gar_recognition") == "earned" and (
            (family == "income" and key == "L1c")
            or (family == "cash" and key == "r11")
            or (family == "balance" and key in {"ar.sky", "re"})
        )
        if override:
            refs.extend(
                s["source_hash"] for m, s in config.get("gar_sources", {}).items() if m <= month
            )
        result["source_paths"] = sorted(set([*result["source_paths"], *refs]))
        if family == "balance":
            result["recognition"] = "closing_balance"
        if result["value"] is not None or result["known_value"] is not None:
            result["reason"] = spec.get("note")
            if override:
                result["reason"] = (
                    (result["reason"] or "")
                    + " Current user decision: direct GAR belongs to its earned month, overriding the reference's receipt-month rule for this stream."
                )
        if dr_override and not inactive_period:
            result["reason"] = (
                (result.get("reason") or "")
                + " Current user decision: direct DR is recognized in its sourced earning months; prior-year earnings are opening receivables/retained earnings, not March 2026 revenue. Monthly split retains estimate quality."
            )
        memo[identity] = result
        visiting.remove(identity)
        return deepcopy(result)

    rows = []
    stack = {}
    for spec in model[KINDS[kind]]["rows"]:
        key = spec.get("id")
        typ = spec["kind"]
        if not key or typ in {"blank", "memo", "flag"} or spec.get("percent"):
            continue
        if kind == "income" and key == "L1c" and config["prime"] != "skybase":
            if any(v not in (0, None) for v in (spec.get("values") or {}).values()):
                raise ValueError("Only Skybase may earn GAR")
            continue
        check = typ == "check"
        if (kind == "cash" and key.startswith("k") and key not in {"k35", "k37", "k38"}) or (
            kind == "balance" and (key.startswith("sd") or (key.startswith("k") and key != "k1"))
        ):
            continue
        if typ == "caption" and check:
            continue
        section = typ in {"section", "caption"}
        depth = {"face": 1, "child": 2, "grandchild": 3}.get(typ, 0)
        parent = stack.get(depth - 1) if depth >= 2 else None
        label = spec.get("label", "").strip()
        if key == "L5":
            label = "Net gains on non-stable assets"
        if key == "r32":
            label = "Net increase in cash and stablecoin balances"
        ident = identifier(kind, key)
        # Demand-only entities have no allocator funding lines, even zero placeholders.
        if config.get("business_model") == "demand_only" and ident.startswith(
            ("investment.", "funding.")
        ):
            continue
        item = dict(
            id=ident,
            label=label,
            parent=parent,
            depth=depth,
            kind="section"
            if section
            else "total"
            if typ in {"total", "main_total"}
            else "subtotal"
            if typ == "subtotal"
            else None,
            check=check,
            aggregation="last"
            if kind == "balance" or key == "k37"
            else "first"
            if key == "k35"
            else "sum",
            metric=inactive("Statement category") if section else cell(kind, key),
            reference_id=key,
        )
        if kind == "income":
            item["source_aggregation"] = "subtotal" if spec.get("formula") else "leaf"
        rows.append(item)
        stack = {k: v for k, v in stack.items() if k < depth}
        stack[depth] = ident
    if kind == "income":
        for alias, original in [
            ("statement.noninterest_expense", "expenses.total"),
            ("demand.total", "statement.demand"),
        ]:
            original_row = next(r for r in rows if r["id"] == original)
            rows.append({**deepcopy(original_row), "id": alias, "display": False})
    if kind == "cash":
        measured = next(r for r in rows if r["id"] == "measured-cash")
        opening = next(r for r in rows if r["id"] == "opening-cash")
        rows.append(
            {**deepcopy(measured), "id": "closing-cash", "label": "Closing cash", "check": True}
        )
        change = combine([measured["metric"], signed(opening["metric"], -1)])
        if inactive_period:
            change = inactive("Before the first reporting month")
        rows.append(
            dict(
                id="measured-change",
                label="Change in measured cash",
                parent=None,
                depth=0,
                kind=None,
                check=True,
                aggregation="sum",
                metric=change,
                components=[dict(id="measured-cash", sign=1), dict(id="opening-cash", sign=-1)],
            )
        )
    return rows


def document(config, cutoff):
    source = config["accounting_reference"]
    statements = {kind: frame(config, cutoff, kind) for kind in KINDS}
    ui_ids = {
        "statement.net_income": "net-income",
        "expenses.total": "noninterest-expense",
        "statement.net_revenue": "net-revenue",
        "statement.noninterest_income": "noninterest-income",
        "statement.net_interest_income": "net-interest",
        "statement.gains": "gains",
        "statement.demand": "demand",
        "statement.investment_income": "interest",
        "statement.cost_of_capital": "funding",
    }
    layout = [
        dict(
            id=ui_ids.get(r["id"], r["id"]),
            label=r["label"],
            parent=ui_ids.get(r["parent"], r["parent"]),
            depth=r["depth"],
            kind=r["kind"],
            metric_id=None if r["kind"] == "section" else r["id"],
        )
        for r in statements["income"]
        if r.get("display", True)
    ]
    return validate_month(
        dict(
            schema_version="entity-month.v1",
            prime=config["prime"],
            cutoff=str(cutoff),
            policy_version=config["policy"],
            configuration_revision=config["revision"],
            **statements,
            statement_rows=layout,
            accounting_reference=source,
            coverage=dict(
                missing_chains=[],
                unclassified_events=0,
                source_kind="approved_accounting_reference",
                chain_coverage_rechecked=False,
            ),
            events=[],
            event_digest=digest([]),
            cash_evidence=dict(
                source_kind="approved_accounting_reference", source=source, chains={}
            ),
            sources=dict(expense_revision=source["sha256"], accounting_reference=source),
            source_cutoffs={kind: str(cutoff) for kind in KINDS},
            closing_positions={},
            limitations=[
                "Reference is authoritative only through " + source["through"],
                "Raw chain event replay is not part of this approved reference publication; use pinned source artifacts.",
            ],
            **(
                {"business_model": config["business_model"]} if config.get("business_model") else {}
            ),
        )
    )


def expense_input(config, original, *, apply_review=True):
    """The dedicated expenses endpoint must agree with the approved statements.

    Keep the old source available by its revision. Staff-function splits absent
    from this reference stay missing; a known aggregate is not redistributed.
    """
    if not config.get("accounting_reference"):
        return original
    from ..cash_flow.model import amount

    result = deepcopy(original)
    model = load(config)
    if apply_review and config["prime"] == "skybase":
        result["lines"].append(dict(
            id="expenses.bug_bounties", label="Bug bounties", parent="expenses.operating",
            values={month: None for month in result["operating_basis"]},
        ))
    for r in result["lines"]:
        for month in r["values"]:
            if month < config["accounting_reference"]["first_month"]:
                r["values"][month] = None
    if config["prime"] == "keel" and config.get("operating_costs_scope") == "sky-funded-excluded":
        for r in result["lines"]:
            if ".engineering" in r["id"] or r["id"].count(".") > 1:
                continue  # Keep unsupplied staff-function detail missing.
            for month in r["values"]:
                if month >= config["accounting_reference"]["first_month"]:
                    r["values"][month] = "0"
        result["scope_policy"] = (
            "D-099/D-101: Sky-funded companies excluded; zero applies to the approved Keel perimeter only"
        )
    for period in model["income_statement"]["periods"]:
        if not period.startswith("2026-"):
            continue
        y, m = map(int, period.split("-"))
        rows = frame(config, date(y, m, calendar.monthrange(y, m)[1]), "income", apply_review=apply_review)
        lookup = {r["id"]: r["metric"] for r in rows}
        for r in result["lines"]:
            cell = lookup.get(r["id"])
            r["values"][period] = str(amount(cell)) if cell and amount(cell) is not None else None
    result["source"] = {
        "file": "Prime Financial Reporting Standard - Framework Proposal.xlsx" if config["accounting_reference"].get("workbook_sha256") else config["accounting_reference"]["artifact"],
        "sheet": config["prime"].capitalize(),
        "sha256": config["accounting_reference"].get("workbook_sha256", config["accounting_reference"]["sha256"]),
        "accounting_reference": config["accounting_reference"],
    }
    if apply_review and config["prime"] == "skybase":
        from .reference_adjustments import SOURCE

        result["source"]["reviewed_awards"] = f"{SOURCE}/skybase/reference/bug_bounties.json"
    return result


def opening_retained(config):
    """Use a sourced opening, never the assets-minus-liabilities residual."""
    if not config.get("accounting_reference"):
        return None
    model = load(config)
    periods = model["balance_sheet"]["periods"]
    opening = "2025-12" if "2025-12" in periods else periods[0]
    y, m = map(int, opening.split("-"))
    rows = frame(config, date(y, m, calendar.monthrange(y, m)[1]), "balance")
    return next(r["metric"] for r in rows if r["id"] == "equity.retained")


def uncovered_income(rows, config, cutoff):
    """Keep later observed amounts, but do not imply missing treasury streams are zero."""
    source = config.get("accounting_reference")
    if not source or str(cutoff)[:7] <= source["through"]:
        return rows
    model = load(config)
    by_id = {r["id"]: r for r in rows}
    gaps = []
    for spec in model["income_statement"]["rows"]:
        ident = identifier("income", spec.get("id", ""))
        if ident != "statement.gains" and not ident.startswith("revenue."):
            continue
        if ident in by_id or not any(
            isinstance(v, (int, float, Decimal)) and v != 0 for v in (spec.get("values") or {}).values()
        ):
            continue
        gaps.append(ident)
        rows.append(
            dict(
                id=ident,
                label=spec["label"],
                parent=None,
                depth=1,
                kind=None,
                aggregation="sum",
                source_aggregation="leaf",
                check=False,
                metric=known(
                    reason="Later source for this reference treasury stream is not yet available"
                ),
            )
        )
    if not gaps:
        return rows
    from ..cash_flow.model import amount

    for key in ["statement.noninterest_income", "statement.net_revenue"]:
        if key not in by_id:
            continue
        cell = by_id[key]["metric"]
        value = amount(cell)
        if value is not None:
            cell.update(
                value=None,
                known_value=str(value),
                status="partial",
                reason="Known components exclude pending treasury streams: " + ", ".join(gaps),
            )
    net = by_id["statement.net_income"]
    if net.get("components"):
        net["metric"] = combine(
            [signed(by_id[t["id"]]["metric"], t["sign"]) for t in net["components"]]
        )
    return rows
