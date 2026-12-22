"""Spark closing stocks from frozen reporting inputs; never accumulate principal flows."""

import base64
import calendar
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext

from .cash_flow.config import REVIEW_POLICY
from .cash_flow.model import amount, metric, total
from .cash_flow.project import annual as cash_annual
from .verification import digest

LEGACY_POLICY = "spark-balance-sheet.closing-stocks.v1"
POLICY = "spark-balance-sheet.closing-stocks.v2"
GROUPS = [
    ("sparklend", "SparkLend", ["S1", "S2", "S3", "S4", "S5"]),
    ("aave", "Aave v3", ["S6", "S7", "S8", "S9", "S35", "S41", "S54"]),
    ("morpho", "Morpho vaults", ["S10", "S11", "S65", "S12", "S13", "S34"]),
    ("maple", "Maple", ["S14", "S15"]),
    ("arkis", "Arkis", ["S18"]),
    ("rwa", "RWA vaults", ["S19", "S20", "S21", "S22"]),
    ("anchorage", "Anchorage", ["S23"]),
    ("amm", "AMM pools", ["S24", "S25", "S61", "S62", "S66"]),
    ("susds", "sUSDS", ["S32", "S37", "S43", "S47", "S51"]),
    ("issuer_tokens", "Yield-earning stablecoin balances", ["S28", "S64"]),
    ("other_vaults", "Other vaults", ["S16", "S17", "S36", "S42"]),
]
SAVINGS = [
    ("S56", "Savings USDC"),
    ("S57", "Savings USDT"),
    ("S58", "Savings ETH"),
    ("S59", "Savings PYUSD"),
    ("S60", "Savings USDC (Avalanche)"),
    ("S63", "Savings USDG"),
]
REWARDS = [("S67", "RLUSD"), ("S68", "PYUSD"), ("S69", "USDG")]


def encode(value):
    return (
        base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode(value, prime, year):
    def require(condition):
        if not condition:
            raise ValueError("Invalid selection")

    try:
        d = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        require(set(d) == {"policy_version", "prime", "year", "as_of", "months"})
        require(
            d["policy_version"] in {POLICY, LEGACY_POLICY}
            and d["prime"] == prime
            and d["year"] == year
        )
        require(
            date.fromisoformat(d["as_of"]).year == year
            and date.fromisoformat(d["as_of"]).isoformat() == d["as_of"]
            and isinstance(d["months"], list)
            and len(d["months"]) == 12
        )
        for i, item in enumerate(d["months"]):
            if item is None:
                continue
            families = {"venues", "cash", "components"} | (
                {"stocks"} if d["policy_version"] == POLICY else set()
            )
            require(set(item) == {"cutoff"} | families)
            require(date.fromisoformat(item["cutoff"]).strftime("%Y-%m") == f"{year}-{i + 1:02}")
            require(date.fromisoformat(item["cutoff"]).isoformat() == item["cutoff"])
            require(any(item[k] for k in families))
            require(
                all(
                    v is None
                    or (
                        isinstance(v, str)
                        and len(v) == 64
                        and all(c in "0123456789abcdef" for c in v)
                    )
                    for k, v in item.items()
                    if k != "cutoff"
                )
            )
        return d
    except (ValueError, TypeError, KeyError):
        raise ValueError("Invalid balance sheet selection") from None


def stock(value=None, *, reason=None, ref=None, quality="supported"):
    result = metric(value, recognition="closing_balance", reason=reason, quality=quality)
    result.update(basis="saved_closing_stock", source_refs=[ref] if ref else [])
    return result


def combine(terms):
    result = total(
        [(key, sign, cell) for key, sign, cell in terms],
        reason="Some closing balances are not yet sourced",
    )
    result.update(
        basis="balance_sheet_components",
        recognition="closing_balance",
        source_refs=sorted({ref for _, _, c in terms for ref in c.get("source_refs", [])}),
    )
    return result


def sheet_allocation_lines(as_of, add):
    """D-047, D-302 and D-069: the Sheet's XLayer Morpho vault, USDG at the ALM Proxies and sDAI
    outside them (``sheet_allocations``), from statements built on 22 Dec 2026."""
    from . import sheet_allocations
    from .sky_rerun_exclusions import applies

    if not applies(str(as_of)):
        return []
    lines = []
    for key in ("xlayer_morpho", "usdg", "sdai"):
        spec = sheet_allocations.balance()[key]
        # The layout puts sDAI under Cash; the builder's measured cash is one line.
        add(spec["line"], spec["label"], "assets" if spec["parent"] == "cash.total" else spec["parent"])
        lines.append((spec, sheet_allocations.months(spec)))
    return lines


def sheet_through():
    from . import sheet_allocations

    return sheet_allocations.through()


def sheet_stock(spec, value, ref):
    from . import sheet_allocations

    if not ref:
        return stock(reason="Selected closing stock publication is unavailable")
    if value is None:
        return stock(reason=sheet_allocations.BEYOND)
    cell = stock(value, ref=ref)
    cell.update(basis=sheet_allocations.BASIS, source_paths=[
        "accounting-reference:" + spec["decision"], sheet_allocations.policy_hash()])
    return cell


def uniswap_fees(cell, document):
    """D-063: from the Sheet of 22 Dec 2026 the S62 fees earned and not collected are Spark's. The
    stored closing kept them out as Sky's (``excluded_sky_fees``); they return to the position."""
    fees = Decimal(document.get("ownership", {}).get("S62", {}).get("excluded_sky_fees", "0"))
    if not fees or cell.get("value") is None:
        return cell
    cell = deepcopy(cell)
    with localcontext() as ctx:
        ctx.prec = 100
        cell["value"] = str(Decimal(cell["value"]) + fees)
    cell["source_paths"] = [*cell.get("source_paths", []), "accounting-reference:D-063"]
    return cell


def annual(year, as_of, inputs, *, selection=None):
    if year != 2026 or as_of.year != year:
        raise ValueError("Balance sheet policy supports Spark 2026")
    policy = selection["policy_version"] if selection else POLICY
    v2 = policy == POLICY
    groups = deepcopy(GROUPS)
    savings = list(SAVINGS)
    if v2:
        groups[0][2].extend(["S70", "S71", "sparklend_weth"])
        groups[2][2].extend(["S72"])
        groups[9] = ("issuer_tokens", "Stablecoin holdings outside cash", [*groups[9][2], "S30"])
        groups[-1][2].append("pau_susdc")
        groups.append(
            (
                "psm",
                "PSM3 holdings",
                ["psm." + ch for ch in ["base", "arbitrum", "optimism", "unichain"]],
            )
        )
        from .balance_sheet_sources import EXTRA_SAVINGS

        savings.extend((key, label) for key, _, _, _, _, label in EXTRA_SAVINGS)
    families = ["venues", "cash", "components"] + (["stocks"] if v2 else [])
    rows, layout, manifest, periods, chosen = {}, [], {}, [], []
    has_savings_control = False
    has_anchorage_principal = False
    has_confirmations = False

    def select_month(m):
        month = f"{year}-{m:02}"
        first, last = date(year, m, 1), date(year, m, calendar.monthrange(year, m)[1])
        expected = min(last, as_of) if first <= as_of else None
        sources = {
            k: [
                r
                for r in inputs.get(k, [])
                if r["cutoff"][:7] == month
                and expected
                and r["cutoff"] <= str(expected)
                and (last > as_of or r["cutoff"] == str(last))
            ]
            for k in families
        }
        if selection:
            selected = selection["months"][m - 1]
        else:
            dates = [
                set(r["cutoff"] for r in source)
                for kind, source in sources.items()
                if kind != "stocks" or source
            ]
            common = set.intersection(*dates)
            candidates = common or set.union(*dates)
            cutoff = max(candidates) if candidates else None
            selected = (
                {
                    "cutoff": cutoff,
                    **{
                        k: max(
                            (r for r in v if r["cutoff"] == cutoff),
                            key=lambda r: r["publication_order"],
                            default={},
                        ).get("revision_id")
                        for k, v in sources.items()
                    },
                }
                if cutoff
                else None
            )
        return month, last, expected, sources, selected

    monthly_sources = [select_month(m) for m in range(1, 13)]
    selected_stocks = {
        selected.get("stocks") for _, _, _, _, selected in monthly_sources if selected
    }
    has_accounting = v2 and any(
        "accounting" in r.get("document", {})
        and r["cutoff"] <= str(as_of)
        and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )
    has_accounting_v2 = has_accounting and any(
        r.get("document", {}).get("accounting", {}).get("schema_version")
        == "spark-bs-accounting.v2"
        and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )

    has_arkis_replay = v2 and any(
        "arkis_investment" in r.get("document", {}) and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )
    has_sky_debt_replay = v2 and any(
        r.get("document", {}).get("sky_direct_debt_replayed") and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )
    has_subproxy_fees = v2 and any(
        "subproxy_fee_stocks" in r.get("document", {}) and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )
    has_opening_equity = any(r.get("document", {}).get("opening_equity") and r["revision_id"] in selected_stocks for r in inputs.get("stocks", []))
    has_opening_parts = any(
        r.get("document", {}).get("opening_equity", {}).get("opening_parts")
        and r["revision_id"] in selected_stocks
        for r in inputs.get("stocks", [])
    )
    has_bridge_stocks = any("bridge_stocks" in r.get("document", {}) and r["revision_id"] in selected_stocks for r in inputs.get("stocks", []))

    selected_cash = {s["cash"] for _, _, _, _, s in monthly_sources if s}
    has_offchain_funds = any(
        "funds-from-offchain" in row["document"]["metrics"] and row["revision_id"] in selected_cash
        for row in inputs["cash"]
    )

    def add(key, label, parent=None, kind=None, components=None):
        depth = next((r["depth"] + 1 for r in layout if r["id"] == parent), 0)
        layout.append(
            dict(
                id=key,
                label=label,
                parent=parent,
                depth=depth,
                kind=kind,
                components=components or [],
            )
        )
        rows[key] = {}

    add("assets", "Assets", kind="section")
    add("cash", "Cash and cash equivalents", "assets")
    if has_bridge_stocks:
        add("bridge_transit", "Assets in bridge transit (verified routes)", "assets")
    add("allocations", "Allocation assets", "assets", "subtotal")
    for group, label, members in groups:
        key = "allocations." + group
        add(key, label, "allocations", "subtotal")
        for venue in members:
            add("position." + venue, venue, key)
        if group == "morpho":
            add("position.steakhouse", "3F x Steakhouse USDC", key)
    add("allocation_gaps", "Other allocation assets", "allocations")
    if v2:
        add("savings_idle", "Savings idle assets outside measured cash", "assets", "subtotal")
        for key, _ in savings:
            add("idle." + key, "Savings idle: " + key, "savings_idle")
    add("nonstable", "Non-stable treasury assets", "assets")
    add("msc_receivable", "MSC receivable from Sky", "assets")
    add("reward_receivables", "Accrued issuer rewards", "assets", "subtotal")
    for venue, label in REWARDS:
        add("reward_receivable." + venue, label, "reward_receivables")
    add("other_receivables", "Other receivables", "assets")
    if has_accounting or has_arkis_replay:
        add(
            "investment.arkis_safe",
            "Equity investments" if has_accounting_v2 or has_arkis_replay else "Arkis SAFE — provisional cost",
            "assets",
        )
    if has_subproxy_fees:
        add("other.subproxy_stable_fees", "Swept SparkLend fee tokens at SubProxy", "assets")
    add("total_assets", "Total assets", kind="total")
    add("liabilities", "Liabilities", kind="section")
    add("sky_debt", "Debt to Sky", "liabilities")
    add("savings", "Savings depositor liabilities", "liabilities", "subtotal")
    for venue, label in savings:
        add("savings." + venue, label, "savings")
    add("savings.eliminations", "Controlled-holder share eliminations", "savings")
    add("msc_payable", "MSC balance due to Sky", "liabilities")
    add("reward_advances", "Prepaid issuer rewards", "liabilities", "subtotal")
    for venue, label in REWARDS:
        add("reward_advance." + venue, label, "reward_advances")
    add("payables", "Accrued expenses and other liabilities", "liabilities")
    add("total_liabilities", "Total liabilities", kind="total")
    add("equity", "Equity", kind="section")
    add("contributed_capital", "Contributed capital and reserves", "equity")
    if has_offchain_funds:
        add("funds_from_offchain", "Funds from off-chain accounts", "equity")
    add("opening_earnings", "Opening retained earnings", "equity")
    add("current_earnings", "Current-year net income", "equity")
    if has_opening_equity:
        if has_opening_parts:
            # D-103: the operating wallets and the allocation system join on lines of their own.
            add("opening_capital", "Opening balance", "equity", "subtotal")
            add("opening_capital.operating_wallets", "Operating wallets", "opening_capital")
            add("opening_capital.allocation_system", "Allocation system", "opening_capital")
        else:
            add("opening_capital", "Opening operating capital (provisional)", "equity")
        add("token_awards", "Prime tokens awarded (provisional)", "equity")
        add("buybacks_equity", "Token buybacks, at cost", "equity")
    add("total_equity", "Total equity", kind="total")
    add("liabilities_equity", "Total liabilities and equity", kind="total")
    if has_accounting or has_sky_debt_replay:
        add("sky_debt_memo", "Sky debt reconciliation", kind="section")
        add("sky_debt_gross", "On-chain debt to Sky", "sky_debt_memo")
        add("sky_debt_sde", "Less: Sky direct exposure", "sky_debt_memo")
    sheet_lines = sheet_allocation_lines(as_of, add) if v2 else []
    for row in layout:
        if row["kind"] == "subtotal":
            row["components"] = [
                {"id": r["id"], "sign": 1} for r in layout if r["parent"] == row["id"]
            ]
    for total_id, section in [
        ("total_assets", "assets"),
        ("total_liabilities", "liabilities"),
        ("total_equity", "equity"),
    ]:
        next(r for r in layout if r["id"] == total_id)["components"] = [
            {"id": r["id"], "sign": 1} for r in layout if r["parent"] == section
        ]
    next(r for r in layout if r["id"] == "liabilities_equity")["components"] = [
        {"id": k, "sign": 1} for k in ["total_liabilities", "total_equity"]
    ]
    for month, last, expected, sources, selected in monthly_sources:
        if selected and (
            not expected
            or selected["cutoff"] > str(expected)
            or (last <= as_of and selected["cutoff"] != str(last))
        ):
            raise ValueError("Balance sheet cutoff differs")
        selected_rows = {}
        for kind, records in sources.items():
            ref = selected[kind] if selected else None
            found = (
                next(
                    (
                        r
                        for r in records
                        if r["revision_id"] == ref and r["cutoff"] == selected["cutoff"]
                    ),
                    None,
                )
                if ref
                else None
            )
            if ref and not found:
                raise LookupError("Retained balance sheet source is unavailable")
            selected_rows[kind] = found
            if found:
                identity = kind + ":" + ref
                manifest[identity] = dict(
                    kind=kind,
                    revision=ref,
                    cutoff=found["cutoff"],
                    source_hash=found.get("document_hash", found.get("result_hash")),
                )
        chosen.append(selected)
        periods.append(
            dict(
                key=month,
                state="future" if not expected else "complete" if last <= as_of else "partial",
                expected_cutoff=str(expected) if expected else None,
                actual_cutoff=selected["cutoff"] if selected else None,
                stale=bool(expected and selected and selected["cutoff"] < str(expected)),
                sources={
                    k: k + ":" + v for k, v in (selected or {}).items() if k != "cutoff" and v
                },
            )
        )
        for key in rows:
            rows[key][month] = (
                stock(reason="Closing balance not yet sourced")
                if expected
                else {**stock(reason="future_period"), "status": "future"}
            )
        if not expected:
            continue
        raw = selected_rows["venues"]
        venue_map = {v["venue_id"]: v for v in (raw or {}).get("venues", [])}
        source_ref = "venues:" + raw["revision_id"] if raw else None

        def position(venue, venue_map=venue_map, source_ref=source_ref):
            v = venue_map.get(venue)
            if (
                not v
                or not v.get("enabled")
                or v.get("status") != "available"
                or v.get("position_value_usd") is None
            ):
                return stock(reason="No supported closing position for this venue")
            value = Decimal(v["position_value_usd"])
            if not value.is_finite():
                raise ValueError("Nonfinite closing position")
            if value < 0 and venue not in {v for v, _ in REWARDS}:
                return stock(reason="Negative closing asset requires separate classification")
            return stock(
                value,
                ref=source_ref,
                quality="estimate" if v.get("method") != "existing" else "supported",
            )

        for _, _, members in groups:
            for venue in members:
                cell = position(venue)
                if amount(cell) and (
                    venue == "S62" or (venue == "S24" and selected["cutoff"] <= "2026-06-25")
                ):
                    cell = stock(
                        reason="Sky/prime closing ownership split is not yet independently sourced"
                    )
                rows["position." + venue][month] = cell
                if venue in venue_map:
                    next(r for r in layout if r["id"] == "position." + venue)["label"] = venue_map[
                        venue
                    ]["label"].split(" (")[0]
        for venue, _ in savings:
            rows["savings." + venue][month] = position(venue)
        for venue, _ in REWARDS:
            c = position(venue)
            for key, sign in [("reward_receivable.", 1), ("reward_advance.", -1)]:
                rows[key + venue][month] = (
                    {
                        **c,
                        "value": str(
                            max(Decimal(0), amount(c) if sign == 1 else amount(c).copy_negate())
                        ),
                    }
                    if c["status"] == "available"
                    else c
                )
        if v2:
            closing = selected_rows["stocks"]
            document = (closing or {}).get("document", {})
            has_anchorage_principal |= "anchorage_principal" in document
            has_confirmations |= "confirmations" in document.get("accounting", {})
            closing_ref = "stocks:" + closing["revision_id"] if closing else None

            def closing_cell(key, family, document=document, closing_ref=closing_ref):
                evidence = document.get(family, {}).get(key)
                if not evidence or evidence.get("status") != "available":
                    return stock(
                        reason=(evidence or {}).get("reason", "Closing chain evidence unavailable")
                    )
                return stock(
                    evidence["value"], ref=closing_ref, quality=evidence.get("quality", "supported")
                )

            if closing:
                for _, _, members in groups:
                    for venue in members:
                        family = (
                            "extra_assets"
                            if venue == "pau_susdc" or venue.startswith("psm.")
                            else "positions"
                        )
                        rows["position." + venue][month] = closing_cell(venue, family)
                        label = document.get(family, {}).get(venue, {}).get("label")
                        if venue == "sparklend_weth":
                            label = "SparkLend WETH"
                        if venue == "pau_susdc":
                            label = "PAU Savings USDC"
                        if label:
                            next(r for r in layout if r["id"] == "position." + venue)["label"] = (
                                label
                            )
                if sheet_lines:
                    rows["position.S62"][month] = uniswap_fees(rows["position.S62"][month], document)
                for venue, _ in savings:
                    rows["savings." + venue][month] = closing_cell(venue, "liabilities")
                    key = "idle." + venue
                    # Absence is zero only when the collector explicitly recorded
                    # that this asset already belongs to measured cash.
                    rows[key][month] = closing_cell(key, "extra_assets")
                debt = document.get("sky_debt", {})
                if debt.get("status") == "available":
                    rows["sky_debt"][month] = stock(debt["value"], ref=closing_ref)
                if "savings_control" in document:
                    has_savings_control = True
                    from .balance_sheet_controls import validate as validate_control

                    control = validate_control(document["savings_control"], document)
                    rows["savings.eliminations"][month] = (
                        {
                            **stock(
                                Decimal(control["value"]).copy_negate()
                                if Decimal(control["value"])
                                else "0",
                                ref=closing_ref,
                            ),
                            "basis": control["basis"],
                        }
                        if control["status"] == "available"
                        else stock(reason=control["reason"], ref=closing_ref)
                    )
        if v2 and closing and "accounting" in document:
            from .balance_sheet_accounting import project

            projected = project(document)
            for key, evidence in projected.items():
                rows[key][month] = (
                    stock(
                        evidence["value"],
                        ref=closing_ref,
                        quality=evidence.get("quality", "supported"),
                    )
                    if evidence["status"] == "available"
                    else stock(reason=evidence["reason"], ref=closing_ref)
                )
        if v2 and closing and "arkis_investment" in document:
            from .balance_sheet_accounting import validate_arkis

            evidence = validate_arkis(
                document["arkis_investment"], document["pins"]["ethereum"]["block"], confirmed=True
            )
            if evidence["status"] == "available":
                rows["investment.arkis_safe"][month] = stock(evidence["value"], ref=closing_ref)
        if v2 and closing and "psm_ownership" in document:
            from .balance_sheet_accounting import validate_psm_offset

            for key, evidence in document["psm_ownership"].items():
                validate_psm_offset(document, key, evidence, date.fromisoformat(document["cutoff"]))
                if evidence["status"] == "available":
                    gross = document["extra_assets"][key]["value"]
                    with localcontext() as context:
                        context.prec = 100
                        spark = Decimal(gross) - Decimal(evidence["value"])
                    rows["position." + key][month] = stock(spark, ref=closing_ref)
        if v2 and closing and document.get("sky_direct_debt_replayed"):
            from .balance_sheet_accounting import project_retained_debt

            for key, value in project_retained_debt(document).items():
                rows[key][month] = stock(value, ref=closing_ref)
        if v2 and closing and "subproxy_fee_stocks" in document:
            from .spark_subproxy_fee_stocks import validate as validate_subproxy_fees

            fees = validate_subproxy_fees(document)
            reported = list(document["subproxy_fee_stocks"].values())
            cell = stock(fees if all(v is not None for v in reported) else None, ref=closing_ref)
            if cell["status"] == "unavailable" and any(v is not None for v in reported):
                cell.update(status="partial", known_value=str(fees))
            rows["other.subproxy_stable_fees"][month] = cell
        if v2 and closing and "genesis_capital" in document:
            from .spark_genesis_capital import validate as validate_genesis

            proof = document["genesis_capital"]
            validate_genesis(proof, document["pins"]["ethereum"]["block"])
            if proof["status"] == "available":
                rows["contributed_capital"][month] = stock(proof["value"], ref=closing_ref)
        comp = selected_rows["components"]
        if v2 and comp:
            # New reporting-only receipt-period publications supersede formula
            # claims. A missing next payment remains unavailable, never prepaid.
            programs = comp.get("document", {}).get("issuer_income", {})
            for venue, program in (("S67", "rlusd"), ("S68", "pyusd")):
                claim = programs.get(program, {})
                if claim.get("basis") == "issuer_observed_payment_period_daily_accrual.v1":
                    complete = claim.get("status") == "available"
                    rows["reward_receivable." + venue][month] = stock(
                        claim.get("closing_receivable_usd") if complete else None,
                        ref="components:" + comp["revision_id"], quality="estimate",
                        reason=None if complete else "Next issuer payment not observed; closing earned claim unavailable")
                    rows["reward_advance." + venue][month] = stock("0", ref="components:" + comp["revision_id"])
        if v2 and comp:
            treasury = comp.get("document", {}).get("treasury", {}).get("gains", {})
            pieces = []
            for key in ["morpho", "morpho_base", "avax", "reserve_nonstable"]:
                evidence = treasury.get(key, {})
                value = evidence.get("inventory_bridge", {}).get("closing_value")
                replay = comp["document"].get("reserve_replay", {})
                value = replay.get("closing", {}).get(key, value)
                pieces.append(
                    (
                        key,
                        1,
                        stock(value, ref="components:" + comp["revision_id"], quality="estimate")
                        if evidence.get("status") == "available" and value is not None
                        else stock(reason="Treasury closing inventory unavailable"),
                    )
                )
            # ALM native/wrapped ETH is outside Ops reserve-token inventory;
            # the supply receipt-token position is already an allocation asset.
            closing = (selected_rows.get("stocks") or {}).get("document", {})
            eth = closing.get("extra_assets", {}).get("alm_eth")
            pieces.append(
                (
                    "alm_eth",
                    1,
                    stock(eth["value"], ref="stocks:" + selected_rows["stocks"]["revision_id"])
                    if eth and eth.get("status") == "available"
                    else stock(reason="ALM ETH closing stock unavailable"),
                )
            )
            other_eth = closing.get("extra_assets", {}).get("other_controlled_eth")
            if other_eth is not None:
                pieces.append(
                    (
                        "other_controlled_eth",
                        1,
                        stock(
                            other_eth["value"],
                            ref="stocks:" + selected_rows["stocks"]["revision_id"],
                        )
                        if other_eth["status"] == "available"
                        else stock(reason="Other controlled-wallet ETH unavailable"),
                    )
                )
            for key in [
                "other_token.LINK", "other_token.EURC", "staked_sky",
                "devco_sky", "controlled_wsteth", "ops_underlyings",
            ]:
                evidence = closing.get("extra_assets", {}).get(key)
                if evidence is not None:
                    next(r for r in layout if r["id"] == "nonstable")["label"] = (
                        "Other treasury assets"
                    )
                    pieces.append(
                        (
                            key,
                            1,
                            stock(
                                evidence["value"],
                                quality=evidence.get("quality", "supported"),
                                ref="stocks:" + selected_rows["stocks"]["revision_id"],
                            )
                            if evidence["status"] == "available"
                            else stock(reason="Other controlled token valuation unavailable"),
                        )
                    )
            rows["nonstable"][month] = combine(pieces)
        native = (comp or {}).get("document", {}).get("steakhouse", {})
        if native.get("status") == "available" and native.get("closing_value") is not None:
            rows["position.steakhouse"][month] = stock(
                native["closing_value"], ref="components:" + comp["revision_id"]
            )
    # Use exactly the selected cash publications, never a newer incompatible cutoff.
    cash_selection = dict(
        prime="spark",
        year=year,
        as_of=str(as_of),
        policy_version=REVIEW_POLICY,
        revisions=[s["cash"] if s else None for s in chosen],
    )
    cash = cash_annual("spark", year, as_of, inputs["cash"], selection=cash_selection)
    cash_lines = {r["id"]: r for r in cash["lines"]}
    cash_documents = {r["revision_id"]: r.get("document", {}) for r in inputs["cash"]}
    earnings = []
    offchain_funds = []
    has_gross_msc = False
    for period, selected in zip(periods, chosen, strict=True):
        month = period["key"]
        if period["state"] == "future":
            continue
        ref = "cash:" + selected["cash"] if selected and selected["cash"] else None
        for target, source in [("cash", "measured-cash")]:
            cell = deepcopy(cash_lines[source]["values"][month])
            cell.update(recognition="closing_balance", source_refs=[ref] if ref else [])
            rows[target][month] = cell
        c = cash_lines["msc-receivable"]["values"][month]
        for target, sign in [("msc_receivable", 1), ("msc_payable", -1)]:
            rows[target][month] = (
                stock(max(Decimal(0), amount(c) if sign == 1 else amount(c).copy_negate()), ref=ref)
                if c["status"] == "available"
                else stock(
                    reason="MSC closing balance requires complete approved entitlement and receipts"
                )
            )
        ni = deepcopy(cash_lines["net-income"]["values"][month])
        # A gross ledger supersedes the legacy net entitlement projection only
        # for the explicitly selected closing snapshot. No cross-leg netting.
        chosen_stock = next(
            (
                r
                for r in inputs.get("stocks", [])
                if selected and r["revision_id"] == selected.get("stocks")
            ),
            None,
        )
        selected_document = (chosen_stock or {}).get("document", {})
        if "operating_payables" in selected_document:
            from .spark_payables import project as payable_project

            cell = payable_project(month, periods, cash_lines, selected_document["operating_payables"])
            cell["source_paths"].extend(cell.get("source_refs", []))
            cell["source_refs"] = ["stocks:" + selected["stocks"]]
            rows["payables"][month] = cell
        if selected_document.get("opening_equity"):
            from .spark_opening_equity import project as equity_project
            for key, cell in equity_project(
                month, periods, cash_lines, selected_document["opening_equity"]
            ).items():
                # The opening policy is carried by this selected stock. Its
                # roll-forwards also depend on each selected historical cash
                # publication, even when a missing expense leaves them partial.
                refs = {"stocks:" + selected["stocks"]}
                if key in {"token_awards", "buybacks_equity"}:
                    refs.update(
                        p["sources"]["cash"]
                        for p in periods
                        if p["key"] <= month and p["sources"].get("cash")
                    )
                cell.update(recognition="closing_balance", source_refs=sorted(refs))
                rows[key][month] = cell
        if "bridge_stocks" in selected_document:
            from .spark_bridge_stocks import validate as bridge_validate
            bridge = bridge_validate(selected_document["bridge_stocks"], selected_document["cutoff"])
            selected_cash = cash_documents.get(selected["cash"], {})
            in_cash = selected_cash.get("cash_perimeter", {}).get("closing", {}).get("bridge")
            routes = bridge["routes"]
            value = bridge["known_value"]
            if in_cash is not None:
                in_cash = bridge_validate(in_cash, selected_document["cutoff"])
                for key in routes.keys() & in_cash["routes"].keys():
                    if routes[key] != in_cash["routes"][key]:
                        raise ValueError("Cash and balance sheet bridge claims differ")
                routes = {key: route for key, route in routes.items() if key not in in_cash["routes"]}
                with localcontext() as ctx:
                    ctx.prec = 100
                    value = str(sum((Decimal(route["value"]) for route in routes.values()), Decimal(0))) if routes else None
            if in_cash is not None and not routes and bridge["known_value"] is not None:
                rows["bridge_transit"][month] = stock("0", ref=ref)
            else:
                rows["bridge_transit"][month] = {
                    **stock(reason=bridge["scope"]), "status": "partial" if value is not None else "unavailable",
                    "known_value": value, "value": None,
                    "source_refs": ["stocks:" + selected["stocks"]],
                }
        ledger = (chosen_stock or {}).get("document", {}).get("msc_ledger")
        if ledger is not None:
            has_gross_msc = True
            from .msc_gross_ledger import validate as validate_msc

            if ledger["cutoff"] != period["actual_cutoff"]:
                raise ValueError("Gross MSC ledger cutoff differs from selected publication")
            gross = validate_msc(ledger)
            stock_ref = "stocks:" + selected["stocks"]
            for target, leg in [("msc_receivable", "receivable"), ("msc_payable", "payable")]:
                rows[target][month] = (
                    stock(gross[leg], ref=stock_ref)
                    if gross["status"] == "available"
                    else stock(reason=gross["reason"], ref=stock_ref)
                )
        ni["source_refs"] = [ref] if ref else []
        earnings.append((month, 1, ni))
        rows["current_earnings"][month] = combine(earnings)
        if has_offchain_funds:
            contribution = deepcopy(cash_lines["funds-from-offchain"]["values"][month])
            contribution["source_refs"] = [ref] if ref else []
            offchain_funds.append((month, 1, contribution))
            closing_funds = combine(offchain_funds)
            rows["funds_from_offchain"][month] = (
                {
                    **closing_funds,
                    "recognition": "closing_balance",
                    "source_paths": closing_funds["source_refs"],
                    "source_refs": [ref],
                }
                if ref
                else stock(reason="Selected closing cash publication is unavailable")
            )
        if sheet_lines:
            ref = "stocks:" + selected["stocks"] if selected and selected.get("stocks") else None
            for spec, amounts in sheet_lines:
                rows[spec["line"]][month] = sheet_stock(
                    spec, amounts.get(month, 0) if month <= sheet_through() else None, ref)
        # Child subtotals precede their parents in evaluation; each amount contributes once.
        for row in sorted(layout, key=lambda r: r["depth"], reverse=True):
            if row["components"]:
                rows[row["id"]][month] = combine(
                    [(c["id"], c["sign"], rows[c["id"]][month]) for c in row["components"]]
                )
        # Root totals depend on the fully calculated section components.
        for key in ["total_assets", "total_liabilities", "total_equity", "liabilities_equity"]:
            row = next(r for r in layout if r["id"] == key)
            rows[key][month] = combine(
                [(c["id"], c["sign"], rows[c["id"]][month]) for c in row["components"]]
            )
    latest = next((p["key"] for p in reversed(periods) if p["state"] != "future"), None)
    result = dict(
        schema_version="balance-sheet.v1",
        policy_version=policy,
        prime="spark",
        year=year,
        as_of=str(as_of),
        periods=periods,
        lines=[
            {
                **r,
                "values": rows[r["id"]],
                "total": deepcopy(rows[r["id"]][latest]) if latest else stock(),
                "aggregation": "last",
            }
            for r in layout
        ],
        total_label="Latest",
        source_manifest=manifest,
        selection=encode(
            dict(policy_version=policy, prime="spark", year=year, as_of=str(as_of), months=chosen)
        ),
        methodology=dict(
            stock_basis="Closing positions, including principal and earned yield; not cumulative cash flows",
            cash="Same measured cash perimeter as the cash flow statement; overlapping raw cash venues excluded",
            savings="Gross closing vault claims, including principal and accrued interest; ETH at closing USD price. Controlled-holder share eliminations remain unsourced",
            rewards="Positive outstanding rewards are receivables; negative accruals are prepaid income liabilities",
            equity="Current-year net income from cash-flow income dependencies; opening equity and contributed capital remain unsourced",
            sky_direct="Nonzero mixed-ownership positions remain unavailable until their closing ownership split is proven",
            completeness="Known subtotals only. Unmapped assets, Sky debt, opening equity and payables remain TBD; equity is never a balancing plug",
        ),
    )
    if has_gross_msc:
        result["methodology"]["msc"] = (
            "Selected gross-ledger snapshots show approved cycle receivables and payables separately, "
            "recognized at month-end and cleared on verified execution dates. This retrospective "
            "obligation view does not restate income; unresolved correction cutoffs remain unavailable."
        )
    if v2:
        result["methodology"].update(
            sky_direct="Owned LP liquidity split at closing: only historically designated USDT legs belong to Sky; prime assets include the remaining legs. Uncollected fees are separately identified in the evidence.",
            closing_sources="Finalized chain snapshots with raw getter evidence and onchain ETH/USD oracle; no BA data is consumed. Stablecoins use the approved USD-par convention.",
            completeness="Known subtotals only. Offchain principal without claim evidence, opening equity, eliminations and payables remain TBD. No balancing plug.",
        )
    if has_accounting:
        result["methodology"].update(
            sky_direct="Historical Atlas-designated legs are excluded from assets and deducted once from gross debt; uncollected LP fees are split by closing principal value. Missing SDE evidence makes net debt unavailable.",
            investments="Arkis SAFE at provisional $4m cost, supported by payment evidence; legal entitlement and impairment await confirmation.",
        )
    if has_accounting_v2:
        result["methodology"].update(
            sky_direct="Historical SDE principal is excluded from assets and deducted once from debt. S62 post-designation fees belong wholly to Sky and are excluded from both Spark assets and the debt deduction. Older v1 snapshots retain their original fee convention.",
            equity="Genesis capital is supported by exact transfer receipts, including the $4.4m advances. Opening earnings, token awards and other equity movements remain unsourced; capital does not complete the equity roll-forward.",
        )
    if has_savings_control:
        result["methodology"].update(
            savings="Gross closing vault claims less evidenced internally held claims, valued on the same closing USD basis. Missing controlled-holder coverage remains TBD.",
            completeness="Known subtotals only. Offchain principal without claim evidence, opening equity and payables remain TBD; eliminations require complete controlled-holder evidence. No balancing plug.",
        )
    if has_anchorage_principal:
        result["methodology"]["anchorage"] = (
            "Estimated loan principal from reviewed escrow/loan-wallet transfers. "
            "August 17 receipt assumes 50M principal and 1,267,944 interest (operator approved); "
            "July OTC return assumes 10M principal and 36,438 interest. "
            "Excludes escrow cash, unrelated payments and unmeasured accrued interest. "
            "New unreviewed loan-route transfers keep the position unavailable; MSC is unchanged."
        )
    if has_confirmations:
        from .balance_sheet_accounting import CONFIRMATIONS

        result["methodology"].update(
            investments=CONFIRMATIONS["arkis_safe"],
            anchorage=CONFIRMATIONS["anchorage"],
            other_holdings_rewards=CONFIRMATIONS["other_holdings_rewards"],
            issuer_reward_confirmation=CONFIRMATIONS["issuer_rewards"],
            confirmation_scope="Applies only to selected stock snapshots carrying the 2026-12-03 confirmations; older snapshots retain their recorded basis",
        )
    if has_opening_equity:
        result['methodology']['equity'] = 'Approved provisional December 2025 opening, then selected monthly income, token compensation and buybacks. Missing monthly evidence stays partial; no balancing plug.'
    if has_bridge_stocks:
        result['methodology']['bridge_transit'] = (
            'Authenticated ALM bridge claims are shown here only when excluded from measured cash; other routes remain unverified.'
            if any(doc.get("cash_perimeter") for doc in cash_documents.values())
            else 'Authenticated canonical USDS and CCTP v1 ALM claims shown separately from cash and deployed positions; other routes remain unverified.'
        )
    selected_components = {s.get("components") for s in chosen if s}
    if any(r["revision_id"] in selected_components and any(
            p.get("basis") == "issuer_observed_payment_period_daily_accrual.v1"
            for p in r.get("document", {}).get("issuer_income", {}).values())
           for r in inputs.get("components", [])):
        result["methodology"]["issuer_reward_confirmation"] = (
            "Selected receipt-period publications supersede contractual formula claims: "
            "PYUSD/RLUSD show only earned parts of observed later payments, no prepayments. "
            "An unobserved next payment leaves the closing claim unavailable. "
            "Other selected legacy months retain their recorded basis; USDG uses receipts."
        )
    result["report_hash"] = digest(result)
    return result
