"""Compose source-backed entity months, retaining unresolved classifications."""

import json
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from importlib.resources import files

from ..cash_flow.collector import TRANSFER
from ..cash_flow.evidence import validate_evidence
from ..verification import digest
from .config import capture_config
from .project import amount, combine, inactive, known, signed, validate_month


def row(key, label, cell=None, **meta):
    return (
        dict(id=key, label=label, metric=cell or known())
        | dict(parent=None, depth=0, kind=None, check=False, aggregation="sum")
        | meta
    )


def subtotal(rows, key, label, terms, **meta):
    indexed = {r["id"]: r for r in rows}
    cell = combine([signed(indexed[k]["metric"], sign) for k, sign in terms])
    existing = next((i for i, r in enumerate(rows) if r["id"] == key), None)
    if existing is not None:
        previous = {
            k: v
            for k, v in rows[existing].items()
            if k not in {"id", "label", "metric", "components"}
        }
        meta = {**previous, **meta}
    result = row(key, label, cell, **meta)
    result["components"] = [dict(id=k, sign=s) for k, s in terms]
    if existing is None:
        rows.append(result)
    else:
        rows[existing] = result
    return result


def income_rows(base, cutoff, config, expense, income_sources=None, native_months=None):
    month = str(cutoff)[:7]
    rows = []
    for r in base["lines"]:
        if r["id"].startswith("expenses.") or r["id"] in {
            "statement.noninterest_expense",
            "statement.net_income",
        }:
            continue
        cell = deepcopy(r["values"][month])
        cell.setdefault("quality", "supported")
        # Preserve source calculations, not a second independently rounded sum.
        rows.append(
            row(
                r["id"],
                r["label"],
                cell,
                family=r.get("family"),
                source_aggregation=r.get("aggregation")
                or ("subtotal" if r["id"].startswith("statement.") else "leaf"),
            )
        )
    if config.get("business_model") == "demand_only":
        from .demand import rows as demand_rows

        rows = demand_rows(base, cutoff, config)
        from .native_income import apply_demand

        rows = apply_demand(rows, (native_months or {}).get(month), cutoff, config)
    if config["prime"] == "osero":
        from .osero import rows as osero_rows

        rows = osero_rows(base, cutoff, config, income_sources or {})
    if config["prime"] == "obex":
        from .obex import rows as obex_rows

        rows = obex_rows(base, cutoff, config)
    import hashlib

    source_ref = (
        hashlib.sha256(
            json.dumps(expense, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        if expense
        else None
    )
    last = cutoff.replace(day=__import__("calendar").monthrange(cutoff.year, cutoff.month)[1])
    excluded_costs = (
        config["prime"] == "keel" and config.get("operating_costs_scope") == "sky-funded-excluded"
    )
    if expense:
        definitions = expense["lines"]
        roots = [
            "expenses.operating",
            "expenses.incentives",
            "expenses.distribution",
            "expenses.other",
        ]
        memo = {}

        def value(key):
            if key in memo:
                return memo[key]
            r = next(r for r in definitions if r["id"] == key)
            children = (
                roots
                if key == "expenses.total"
                else [x["id"] for x in definitions if x["parent"] == key]
            )
            if excluded_costs:
                cell = known(
                    "0",
                    refs=[source_ref, config["revision"]],
                    reason="D-099/D-101: Sky-funded operating companies are outside Keel's approved perimeter",
                )
            elif cutoff != last:
                cell = known(reason="Only full-month expense schedule supplied", quality="estimate")
            elif children:
                children_cells = [value(k) for k in children]
                supplied = r["values"].get(month)
                # A supported parent with unsupplied splits is one expense,
                # not zero and not an additional amount beside its children.
                cell = (
                    known(supplied, quality="estimate", refs=[source_ref])
                    if supplied is not None
                    and any(c["status"] != "available" for c in children_cells)
                    else combine(children_cells)
                )
            else:
                cell = known(
                    r["values"].get(month),
                    quality="estimate",
                    reason="Expense schedule amount not supplied",
                    refs=[source_ref],
                )
            memo[key] = cell
            return cell

        for r in definitions:
            cell = value(r["id"])
            cell["quality"] = "supported" if excluded_costs else "estimate"
            parent = r["parent"]
            depth = 1
            while parent:
                depth += 1
                parent = next(x for x in definitions if x["id"] == parent)["parent"]
            children = [x for x in definitions if x["parent"] == r["id"]]
            rows.append(
                row(
                    r["id"],
                    r["label"],
                    cell,
                    parent=r["parent"],
                    depth=depth,
                    source_aggregation="subtotal"
                    if children or r["id"] == "expenses.total"
                    else "leaf",
                )
            )
    else:
        rows.append(
            row(
                "expenses.total",
                "Total noninterest expense",
                known(reason="Approved expense schedule not supplied"),
            )
        )
    from .native_income import apply_expenses

    rows = apply_expenses(rows, (native_months or {}).get(month), cutoff, config)
    expense_total = next(r for r in rows if r["id"] == "expenses.total")
    rows.append(
        row(
            "statement.noninterest_expense",
            "Total noninterest expense",
            deepcopy(expense_total["metric"]),
        )
    )
    subtotal(
        rows,
        "statement.net_income",
        "Net income",
        [("statement.net_revenue", 1), ("statement.noninterest_expense", -1)],
    )
    if str(cutoff) < config["active_from"]:
        for r in rows:
            r["metric"] = inactive("Before operating activity/entitlement start")
        # Before launch, no summed components imply a financial zero.
        for r in rows:
            r.pop("components", None)
    from .native_income import apply

    if config.get("business_model") != "demand_only" and str(cutoff) >= config["active_from"]:
        rows = apply(rows, (native_months or {}).get(month), cutoff, config)
    return rows, source_ref


def balance_cells(evidence, config, cash_values, name):
    """(chain, owner, cell) for each cash-token balance read at ``name``."""
    result = []
    for ch, source in evidence["chains"].items():
        for b in source.get("balances", []):
            token = config["tokens"][ch][b["token"]]
            if not token["cash"]:
                continue
            result.append(
                (
                    ch,
                    b["owner"],
                    known(
                        (
                            Decimal(
                                cash_values["balances"][
                                    ":".join((ch, b["token"], b["owner"], name))
                                ]
                            )
                            if token.get("cash_vault") and int(b[name])
                            else Decimal(b[name]) / 10 ** token["decimals"]
                        )
                        if b.get(name) is not None
                        else None,
                        recognition="closing_balance",
                        refs=[ch + ":" + b["owner"] + ":" + b["token"]],
                    ),
                )
            )
    return result


def cash_rows(evidence, income, config, payments, native=None):
    from .distributions import classify_cash as classify_facility_cash
    from .gar import receipt_period

    capture = capture_config(config)
    validate_evidence(evidence, capture)
    events = []
    from ..cash_flow.accuracy import principal_splits

    splits, basis_failures = principal_splits(evidence.get("accuracy"), capture, evidence)
    missing = sorted(
        set(config.get("unconfigured_cash_scopes", []))
        | {ch for ch, s in evidence["chains"].items() if s["status"] == "unavailable"}
    )
    partial = sorted(ch for ch, s in evidence["chains"].items() if s["status"] == "partial")
    from .cash_valuations import verified as verified_cash_values

    cash_values = verified_cash_values(evidence)
    # Do not silently price yield-bearing cash-equivalent shares at one dollar.
    # The approved Obex snapshots value these at convertToAssets; live capture
    # currently proves absence only. A nonzero holding/flow needs that valuation.
    for ch, source in evidence["chains"].items():
        share_tokens = {a for a, t in config["tokens"][ch].items() if t.get("cash_vault")}
        has_share_balance = any(
            b["token"] in share_tokens
            and any(int(b.get(k) or 0) != 0 for k in ("opening", "closing"))
            for b in source.get("balances", [])
        )
        has_share_event = any(
            e["address"] in share_tokens and int(e["data"], 16) != 0
            for e in source.get("events", [])
        )
        if (has_share_balance or has_share_event) and not cash_values:
            raise ValueError(
                "Nonzero cash-equivalent shares require underlying valuation before publication"
            )
    opening = [cell for _, _, cell in balance_cells(evidence, config, cash_values, "opening")]
    closing = [cell for _, _, cell in balance_cells(evidence, config, cash_values, "closing")]
    balances_complete = not missing and not partial
    opening_cash = combine(opening) if opening else known(reason="No cash balance evidence")
    closing_cash = combine(closing) if closing else known(reason="No cash balance evidence")
    for c in [opening_cash, closing_cash]:
        if not balances_complete and amount(c) is not None:
            c.update(
                value=None,
                known_value=str(amount(c)),
                status="partial",
                reason="Missing chain/cash balance coverage",
            )
    payment_map = {
        (r["Tx hash"].lower(), int(r["Log index"])): r
        for r in payments["records"]
        if r["Log index"]
    }
    if len(payment_map) != sum(bool(r["Log index"]) for r in payments["records"]):
        raise ValueError("Duplicate settlement payment evidence")
    seen = set()
    for ch, source in evidence["chains"].items():
        wallets = config["wallets"][ch]
        for event in source.get("events", []):
            if event["topic0"] != TRANSFER:
                continue
            sender = "0x" + event["topic1"][-40:]
            recipient = "0x" + event["topic2"][-40:]
            token = config["tokens"][ch][event["address"]]
            payment = None
            gar_month = receipt_period(event, config)
            inside_from = sender in wallets
            inside_to = recipient in wallets
            if not token["cash"]:
                # Capturing an issuer token for allocation/reward accounting
                # does not make it cash. Retain the log without a cash amount.
                line = "noncash-holding"
                value = Decimal(0)
            elif inside_from == inside_to:
                line = "internal-routing"
                value = Decimal(0)
            else:
                event_units = int(event["data"], 16)
                value = (
                    Decimal(cash_values["events"][f"{ch}:{event['tx_hash']}:{event['log_index']}"])
                    if token.get("cash_vault") and event_units
                    else Decimal(event_units) / 10 ** token["decimals"]
                ) * (1 if inside_to else -1)
                payment = payment_map.get((event["tx_hash"].lower(), event["log_index"]))
                # A reviewed record names its chain; records without one are Ethereum.
                if payment and payment.get("Chain", "ethereum") != ch:
                    payment = None
                if value == 0:
                    # Retain raw spam evidence, without inventing a missing cash flow.
                    line = "internal-routing"
                elif (
                    payment
                    and recipient == payment["Receiving wallet"].lower()
                    and (not payment.get("Sending wallet") or sender == payment["Sending wallet"].lower())
                    and (
                        event["address"] == payment["Token"].lower()
                        if payment.get("Token")
                        else token["symbol"] == "USDS"
                    )
                    and value == Decimal(payment.get("Amount") or payment["USDS"])
                ):
                    if payment.get(
                        "reporting_classification"
                    ) == "external_capital" and not config.get("external_capital"):
                        raise ValueError("External capital lacks a configured financing row")
                    line = (
                        "external-capital"
                        if payment.get("reporting_classification") == "external_capital"
                        else "sky-expense-advances"
                        if payment.get("reporting_classification") == "sky_expense_advance"
                        else "sky-direct-cash"
                        if payment.get("reporting_classification") == "sky_direct_cash"
                        else "expenses-paid"
                        if payment.get("reporting_classification") == "operating_expenses_paid"
                        else "investments"
                        if payment.get("reporting_classification")
                        in {"investment_purchase", "desk_receivable"}
                        else "partner-revenue-share-receipts"
                        if payment.get("reporting_classification") == "partner_revenue_share_collection"
                        else "external-receipts"
                        if payment.get("reporting_classification") == "external_operating_receipt"
                        else "sky-contributions"
                        if payment.get("reporting_classification") == "contributed_capital"
                        else "sky-demand-receipts"
                        if payment["Kind"] == "settlement cycle"
                        or payment.get("reporting_classification") == "operating_receipt"
                        else "unclassified"
                    )
                elif inside_to and gar_month:
                    line = "sky-demand-receipts"
                elif (sender if inside_to else recipient) in config.get(
                    "borrowing_buffers", {}
                ).get(ch, []) and token["symbol"] == "USDS":
                    line = "usds-drawn"
                elif inside_to and any(
                    p["chain"] == ch and p["payer"] == sender and p["token"] == event["address"]
                    for p in config.get("income_payers", [])
                ):
                    line = "external-receipts"
                elif not inside_to and recipient in config.get("investment_contracts", {}).get(
                    ch, []
                ):
                    # Supplied underlying is invested capital. An incoming
                    # redemption still needs its principal/interest split.
                    line = "allocation-changes"
                elif (
                    not inside_to
                    and recipient in config.get("expense_counterparties", {}).get(ch, {})
                    and datetime.fromtimestamp(event["timestamp"], UTC).date().isoformat()
                    <= config["expense_counterparties"][ch][recipient]["through"]
                ):
                    line = "expenses-paid"
                elif (
                    not inside_to
                    and sender in config.get("operating_payment_wallets", {}).get(ch, [])
                    and recipient not in config.get("routing_contracts", {}).get(ch, [])
                ):
                    line = "expenses-paid"
                else:
                    line = "unclassified"
            identity = f"{ch}:{event['tx_hash']}:{event['log_index']}"
            if identity in config.get("cash_tests", []):
                if (
                    token["symbol"] != "USDS"
                    or abs(value) != 1
                    or "0x210cfcf53d1f9648c1c4dcaee677f0cb06914364" not in (sender, recipient)
                ):
                    raise ValueError("Reviewed Sky test movement differs from chain")
                line = "test-with-sky"
            if identity in seen:
                raise ValueError("Duplicate entity cash log")
            seen.add(identity)
            events.append(
                dict(
                    id=identity,
                    source_event_id=identity,
                    chain=ch,
                    block=event["block"],
                    log_index=event["log_index"],
                    tx_hash=event["tx_hash"],
                    timestamp=event["timestamp"],
                    date=datetime.fromtimestamp(event["timestamp"], UTC).date().isoformat(),
                    token=event["address"],
                    **{"from": sender, "to": recipient},
                    line_id=line,
                    amount_usd=str(value),
                    quality="estimate"
                    if line == "expenses-paid"
                    else (payment or {}).get("quality", "supported"),
                    reason=(payment or {}).get(
                        "Source", "Historical settlement payment matched exactly"
                    )
                    if line == "sky-demand-receipts" or (payment and line in {"external-receipts", "partner-revenue-share-receipts", "sky-direct-cash", "expenses-paid", "investments", "sky-expense-advances"})
                    else "Unresolved external cash purpose/principal split"
                    if line == "unclassified"
                    else "Allocation token transfer; excluded from cash balances and flows"
                    if line == "noncash-holding"
                    else None,
                )
            )
            if gar_month and line == "sky-demand-receipts":
                events[-1]["earned_period"] = gar_month
                events[-1]["reason"] = "Core Council GAR receipt; income belongs to " + gar_month
            for facility in config.get("distribution_facility_cash", {}).values():
                classify_facility_cash(events[-1], facility)
    from .maple_cash import classify as classify_maple_cash

    basis_failures.update(classify_maple_cash(events, evidence, config))
    from .indexed_lending_cash import classify as classify_lending_cash

    basis_failures.update(classify_lending_cash(events, evidence, config))

    # Cost-basis reconstruction follows share transfers since inception and
    # independently reconciles closing share balances. No spot-price guess.
    used_splits = set()
    partitioned = []
    for event in events:
        value = Decimal(event["amount_usd"])
        equivalent_cash = [
            e
            for e in events
            if e["chain"] == event["chain"]
            and e["tx_hash"] == event["tx_hash"]
            and e["to"] == event["to"]
            and e["token"] == event["token"]
            and Decimal(e["amount_usd"]) == value
        ]
        candidates = [
            (key, s)
            for key, s in splits.items()
            if key not in used_splits
            and value > 0
            and s["chain"] == event["chain"]
            and s["tx_hash"] == event["tx_hash"]
            and s["asset"] == event["token"]
            and s["receiver"] == event["to"]
            and Decimal(s["assets_units"]) / 10 ** s["decimals"] == value
        ]
        if (
            event["line_id"] == "unclassified"
            and len(candidates) == 1
            and len(equivalent_cash) == 1
        ):
            key, split = candidates[0]
            used_splits.add(key)
            for name, line in [
                ("principal", "allocation-changes"),
                ("interest", "external-receipts"),
            ]:
                partitioned.append(
                    {
                        **event,
                        "id": event["id"] + ":" + name,
                        "line_id": line,
                        "amount_usd": str(
                            Decimal(split[name + "_units"]) / 10 ** split["decimals"]
                        ),
                        "reason": "Verified ERC4626 lifetime weighted-average cost basis",
                        "classification_evidence": {
                            "semantic_event": key,
                            "history_digest": split["history_digest"],
                        },
                    }
                )
        else:
            partitioned.append(event)
    events = partitioned
    # Authenticate atomic converter/PSM cash legs and require exact conservation.
    # A missing leg or even a small fee remains unresolved, never rounded away.
    routing = {}
    for event in events:
        peer = event["from"] if Decimal(event["amount_usd"]) > 0 else event["to"]
        if event["line_id"] == "unclassified" and peer in config.get("routing_contracts", {}).get(
            event["chain"], []
        ):
            routing.setdefault((event["chain"], event["tx_hash"]), []).append(event)
    for group in routing.values():
        values = [Decimal(e["amount_usd"]) for e in group]
        if len(values) >= 2 and min(values) < 0 < max(values) and sum(values) == 0:
            for event in group:
                event.update(
                    line_id="internal-routing",
                    reason="Complete atomic stablecoin conversion; exact cash conservation",
                )
    if config["prime"] == "skybase" and native:
        from .skybase_treasury import cash_classifications

        classified = cash_classifications(native.get("treasury"))
        for event in events:
            fact = classified.get(event["id"])
            if fact:
                if (
                    Decimal(event["amount_usd"]) != fact["amount"]
                    or event["token"] != fact["token"]
                ):
                    raise ValueError("Treasury classification differs from captured transfer")
                event.update(
                    line_id=fact["line"],
                    reason="Native treasury cash leg; receipt-basis incentives already in net income",
                )
    from .share_sale_cash import classifications as share_sale_classifications

    matched_sales = share_sale_classifications(native)
    from .coin_cash import classifications as coin_cash_classifications

    conversions = coin_cash_classifications(native)
    from .curve_cash import classifications as curve_classifications

    liquidity = curve_classifications(native)
    for classified in (conversions, liquidity):
        if matched_sales.keys() & classified.keys():
            raise ValueError("Allocation cash cannot be classified twice")
        matched_sales.update(classified)
    for event in events:
        sale = matched_sales.get(event["id"])
        if sale:
            if event["token"] != sale["token"] or Decimal(event["amount_usd"]) != sale["amount"]:
                raise ValueError("Matched allocation cash differs from captured statement cash")
            event.update(
                line_id="allocation-changes",
                reason="Actual underlying cash of Curve LP capital; revenue excludes deposits/withdrawals"
                if event["id"] in liquidity
                else "Actual cash leg of allocation conversion; revenue is only the stock/capital difference"
                if event["id"] in conversions
                else "Actual cash proceeds of matched share sale; revenue is only the stock/capital difference",
            )
    if config["prime"] == "grove":
        from .grove_sky_cash import classify as classify_sky_cash

        classify_sky_cash(events, evidence, config, native)
    events.sort(key=lambda e: (e["chain"], e["block"], e["log_index"], e["id"]))
    unknown = [
        e for e in events if e["line_id"] == "unclassified" and Decimal(e["amount_usd"]) != 0
    ]
    transfer_complete = not missing and all(
        s.get("events_complete", s["status"] == "available") for s in evidence["chains"].values()
    )

    def cash(key):
        value = sum((Decimal(e["amount_usd"]) for e in events if e["line_id"] == key), Decimal(0))
        return known(
            value,
            complete=transfer_complete and not unknown,
            recognition="receipt",
            quality="estimate"
            if any(e["quality"] == "estimate" for e in events if e["line_id"] == key)
            else "supported",
            reason="Unclassified external flows or missing chains remain",
            refs=[e["id"] for e in events if e["line_id"] == key],
        )

    indexed = {r["id"]: r["metric"] for r in income}
    rows = []
    rows.append(row("operating", "Operating activities", kind="section"))
    # Grove uses a direct operating cash subtotal. Its accrued bridge
    # previously canceled in full, and can reference a different income
    # revision while an approved income statement is held for coverage.
    operating = []
    if config["prime"] != "grove":
        rows.append(
            row("net-income", "Net income", deepcopy(indexed["statement.net_income"]), depth=1)
        )
        rows.append(
            row(
                "non-cash",
                "Income and funding accrued, reversed",
                signed(indexed["statement.net_revenue"], -1),
                depth=1,
            )
        )
        expense_reversal = [indexed["statement.noninterest_expense"]]
        if config["prime"] == "skybase" and native:
            expense_reversal.append(signed(indexed["expenses.stablecoin"], -1))
        rows.append(
            row("expenses-booked", "Expenses booked, reversed", combine(expense_reversal), depth=1)
        )
        operating = ["net-income", "non-cash", "expenses-booked"]
    else:
        rows.append(
            row("net-income", "Net income", inactive("Grove uses direct operating cash flows"), depth=1)
        )
    operating_receipts = [
        ("sky-demand-receipts", "Sky settlement receipts"),
        ("external-receipts", "External operating receipts"),
    ]
    if config["prime"] == "grove":
        operating_receipts.append(("partner-revenue-share-receipts", "Partner revenue share received"))
    operating_entries = [*operating_receipts, ("expenses-paid", "Operating expenses paid")]
    for key, label in operating_entries:
        rows.append(row(key, label, cash(key), depth=1))
    subtotal(
        rows,
        "net-operating",
        "Net cash from operating activities",
        [(k, 1) for k in [*operating, *(key for key, _ in operating_entries)]],
        kind="subtotal",
    )
    rows.append(row("investing", "Investing activities", kind="section"))
    rows.append(
        row("allocation-changes", "Net change in allocations", cash("allocation-changes"), depth=1)
    )
    rows.append(row("investments", "Purchases and proceeds of investments" if config["prime"] == "grove" else "Equity investments", cash("investments"), depth=1))
    subtotal(
        rows,
        "net-investing",
        "Net cash from investing activities",
        [("allocation-changes", 1), ("investments", 1)],
        kind="subtotal",
    )
    rows.append(row("financing", "Financing activities", kind="section"))
    if config["prime"] == "grove":
        rows.append(row("usds-drawn", "Net debt drawn / repaid", depth=1))
        rows.extend(
            [
                row(
                    "usds-drawn.gross", "Allocator draws / repayments", cash("usds-drawn"),
                    parent="usds-drawn", depth=2,
                ),
                row(
                    "usds-drawn.sky-direct", "Sky-direct allocation cash", cash("sky-direct-cash"),
                    parent="usds-drawn", depth=2,
                ),
            ]
        )
        subtotal(
            rows,
            "usds-drawn",
            "Net debt drawn / repaid",
            [("usds-drawn.gross", 1), ("usds-drawn.sky-direct", 1)],
            depth=1,
        )
    else:
        rows.append(row("usds-drawn", "Net debt drawn / repaid", cash("usds-drawn"), depth=1))
    rows.append(
        row("sky-contributions", "Contributed capital received", cash("sky-contributions"), depth=1)
    )
    if config["prime"] == "grove":
        rows.append(
            row("sky-expense-advances", "Reimbursable advances from Sky", cash("sky-expense-advances"), depth=1)
        )
    if config.get("external_capital"):
        rows.append(
            row("external-capital", "External capital raised", cash("external-capital"), depth=1)
        )
    subtotal(
        rows,
        "net-financing",
        "Net cash from financing activities",
        [("usds-drawn", 1), ("sky-contributions", 1)]
        + ([("external-capital", 1)] if config.get("external_capital") else [])
        + ([("sky-expense-advances", 1)] if config["prime"] == "grove" else []),
        kind="subtotal",
    )
    subtotal(
        rows,
        "net-cash-change",
        "Net increase in cash and stablecoin balances",
        [(k, 1) for k in ["net-operating", "net-investing", "net-financing"]],
        kind="total",
    )
    rows.append(
        row("opening-cash", "Opening cash balance", opening_cash, check=True, aggregation="first")
    )
    rows.append(
        row(
            "closing-cash",
            "Closing cash per statement",
            combine(
                [opening_cash, next(r["metric"] for r in rows if r["id"] == "net-cash-change")]
            ),
            check=True,
            aggregation="last",
        )
    )
    rows.append(
        row(
            "measured-cash",
            "Cash measured at month end",
            closing_cash,
            check=True,
            aggregation="last",
        )
    )
    subtotal(
        rows,
        "measured-change",
        "Change in measured cash",
        [("measured-cash", 1), ("opening-cash", -1)],
        check=True,
    )
    subtotal(
        rows,
        "reconciliation-gap",
        "Reconciliation gap",
        [("measured-change", 1), ("net-cash-change", -1)],
        check=True,
    )
    rows.append(
        row(
            "unclassified-net",
            "Unclassified cash movements, net",
            known(
                sum((Decimal(e["amount_usd"]) for e in unknown), Decimal(0)),
                complete=transfer_complete,
                recognition="receipt",
            ),
            check=True,
        )
    )
    coverage = dict(
        missing_chains=missing,
        partial_chains=partial,
        unclassified_events=len(unknown),
        classification_complete=False,
        savings_failures={},
        allocation_basis_failures=basis_failures,
        scope_limitations=config["limitations"],
        event_count=len(events),
        cash_registry_hash=digest(config["tokens"]),
    )
    if config.get("business_model") == "demand_only":
        rows = [
            r
            for r in rows
            if r["id"] != "allocation-changes"
            and (r["id"] != "investments" or config["prime"] == "skybase")
        ]
        next(r for r in rows if r["id"] == "net-investing").pop("components", None)
        next(r for r in rows if r["id"] == "sky-demand-receipts")["label"] = (
            "Sky demand-side receipts"
        )
    return rows, events, coverage


def balance_rows(
    raw,
    base,
    cutoff,
    cash,
    config,
    debt,
    cumulative_income,
    stocks,
    capital=None,
    sky_direct_assets=None,
    income_by_month=None,
):
    rows = [row("assets", "Assets", kind="section", aggregation="last")]
    cash_value = next(r["metric"] for r in cash if r["id"] == "measured-cash")
    rows.append(
        row(
            "assets.cash",
            "Cash and cash equivalents",
            deepcopy(cash_value),
            aggregation="last",
            depth=1,
        )
    )
    rows.append(row("assets.allocations", "Allocation assets", aggregation="last", depth=1))
    views = {
        v["venue_id"]: v
        for v in (raw or {}).get("venue_views", {}).get("reporting", [])
        if v.get("enabled")
    }
    investments = []
    for spec in config["venues"]:
        vid = spec["id"]
        if (
            not spec.get("reporting", {}).get("enabled", True)
            or vid in config["cash_venue_ids"]
            or vid in config.get("cash_equivalent_venue_ids", [])
            or vid in config["noncash_venues"]
        ):
            continue
        if spec.get("start_date") and str(cutoff) < spec["start_date"]:
            rows.append(
                row(
                    "assets.venue." + vid,
                    spec["label"],
                    inactive("Before the venue's reporting start date"),
                    aggregation="last",
                    parent="assets.allocations",
                    depth=2,
                )
            )
            continue
        item = views.get(vid, {})
        fallback = stocks.get(vid)
        facility = config.get("distribution_facility_cash", {}).get(vid)
        # A freshly reconstructed reporting stock supersedes a retained MSC
        # view. If its read failed, keep the gap instead of silently restoring
        # an older stock with different pending-claim/ownership assumptions.
        value = (
            (fallback["value"] if fallback.get("status") == "available" else None)
            if fallback is not None
            else (
                item.get("position_value_usd")
                if not facility and item.get("status") == "available"
                else None
            )
        )
        if vid in config["ownership_pending"] and value is not None and Decimal(value) != 0:
            value = None
        cell = known(
            value,
            recognition="closing_balance",
            reason="Closing position/ownership evidence unavailable",
            refs=[vid],
        )
        if value is not None and fallback and fallback.get("closing_evidence"):
            cell["closing_evidence"] = fallback["closing_evidence"]
        if value is not None and facility and fallback:
            cell["quality"] = fallback["quality"]
            cell["source_paths"] = [vid, *fallback["source_paths"]]
        investments.append("assets.venue." + vid)
        rows.append(
            row(
                "assets.venue." + vid,
                facility["label"] if facility else spec["label"],
                cell,
                aggregation="last",
                parent="assets.allocations",
                depth=2,
            )
        )
    # Offchain schedules give actual closing principal/receivables, not a
    # guessed balance derived from cash distributions or the income residual.
    for position in base.get("offchain_positions", []):
        if position["source_venue_id"] not in config["noncash_venues"]:
            continue
        observed = position.get("values", {}).get(str(cutoff)[:7])
        metrics = (
            observed.get("metrics", {})
            if observed and observed["period_end"] == str(cutoff)
            else {}
        )
        cells = [
            metrics.get(k, known(reason="Offchain closing schedule missing"))
            for k in ["closing_principal", "closing_receivable"]
        ]
        for c in cells:
            c.setdefault("quality", "estimate")
        vid = "assets.venue." + position["source_venue_id"]
        investments.append(vid)
        rows.append(
            row(
                vid,
                position["label"],
                combine(cells),
                aggregation="last",
                parent="assets.allocations",
                depth=2,
            )
        )
    subtotal(
        rows,
        "assets.allocations",
        "Allocation assets",
        [(k, 1) for k in investments],
        aggregation="last",
        depth=1,
    )
    rows.append(
        row(
            "assets.other",
            "Other assets and receivables",
            known(
                reason="Complete treasury/receivable inventory not supplied",
                recognition="closing_balance",
            ),
            aggregation="last",
            depth=1,
        )
    )
    if config.get("business_model") == "demand_only":
        if investments:
            raise ValueError("Demand-only entity unexpectedly has investment assets")
        rows = [r for r in rows if r["id"] != "assets.allocations"]
    subtotal(
        rows,
        "assets.total",
        "Total assets",
        [
            (k, 1)
            for k in (
                ["assets.cash", "assets.other"]
                if config.get("business_model") == "demand_only"
                else ["assets.cash", "assets.allocations", "assets.other"]
            )
        ],
        aggregation="last",
        kind="total",
    )
    rows.append(row("liabilities", "Liabilities", kind="section", aggregation="last"))
    rows.append(row("liabilities.sky", "Gross Sky debt", debt, aggregation="last", depth=1))
    if config.get("net_sky_direct_closing_stocks"):
        deduction = sky_direct_assets or known(
            reason="Closing Sky ownership deduction unavailable", recognition="closing_balance"
        )
        rows.append(
            row(
                "liabilities.sky.gross",
                "Gross Sky debt",
                deepcopy(debt),
                parent="liabilities.sky",
                depth=2,
                aggregation="last",
            )
        )
        rows.append(
            row(
                "liabilities.sky.direct_assets",
                "Sky direct assets, deducted",
                deepcopy(deduction),
                parent="liabilities.sky",
                depth=2,
                aggregation="last",
            )
        )
        subtotal(
            rows,
            "liabilities.sky",
            "Debt to Sky, net of Sky direct exposure",
            [("liabilities.sky.gross", 1), ("liabilities.sky.direct_assets", -1)],
            depth=1,
            aggregation="last",
        )
    rows.append(
        row(
            "liabilities.other",
            "Other liabilities and payables",
            known(
                reason="Opening payables and complete liability inventory not supplied",
                recognition="closing_balance",
            ),
            aggregation="last",
            depth=1,
        )
    )
    subtotal(
        rows,
        "liabilities.total",
        "Total liabilities",
        [("liabilities.sky", 1), ("liabilities.other", 1)],
        aggregation="last",
        kind="subtotal",
    )
    rows.append(row("equity", "Equity", kind="section", aggregation="last"))
    # Opening earnings come from a historical roll-forward or a reviewed,
    # provisional opening decision. They cannot be derived from the gap.
    retained = None
    opening = config.get("opening_earnings", {})
    if opening.get("method") == "prelaunch_expenses":
        from .config import expenses
        from .prior_expenses import prelaunch

        retained = prelaunch(config, cutoff, expenses(config["prime"]))
    elif (
        opening.get("method") == "approved_provisional_opening.v1"
        and opening.get("as_of") == f"{cutoff.year - 1}-12-31"
        and opening.get("source_refs")
        and opening.get("rationale")
    ):
        try:
            value = Decimal(opening.get("value_usd", "NaN"))
        except (InvalidOperation, TypeError):
            value = Decimal("NaN")
        if value.is_finite():
            retained = known(
                value, quality="estimate", refs=[*opening["source_refs"], digest(opening)]
            )
            retained.update(
                basis="authored_provisional_opening_pending_independent_replay",
                reason=opening["rationale"],
            )
    for key, label in [
        ("capital", "Contributed capital"),
        ("retained", "Opening retained earnings"),
        ("current", "Current-year net income"),
    ]:
        cell = (
            deepcopy(cumulative_income)
            if key == "current"
            else deepcopy(capital)
            if key == "capital" and capital is not None
            else deepcopy(retained)
            if key == "retained" and retained is not None
            else known(
                reason="Independent opening equity not supplied", recognition="closing_balance"
            )
        )
        cell["recognition"] = "closing_balance"
        rows.append(row("equity." + key, label, cell, aggregation="last", depth=1))
    equity_terms = ["equity.capital", "equity.retained", "equity.current"]
    if config.get("contributor_grant"):
        from .grants import accrued as grant_accrued
        from .grants import other_awards

        grant = grant_accrued(config["contributor_grant"], cutoff)
        rows.append(row("equity.token_awards", "Prime tokens awarded", aggregation="last", depth=1))
        contributor = "equity.token_awards.contributor"
        rows.append(
            row(
                contributor,
                "Contributor token awards",
                known(
                    grant["grant_cumulative_value_usd"],
                    quality="estimate",
                    recognition="closing_balance",
                    refs=grant["source_paths"],
                ),
                aggregation="last",
                parent="equity.token_awards",
                depth=2,
            )
        )
        terms = [(contributor, 1)]
        if config.get("own_token_awards"):
            awards = other_awards(config["own_token_awards"], income_by_month or {}, cutoff)
            for key, label in (
                ("incentives", "Own-token incentives"),
                ("listing", "Own-token listing awards"),
            ):
                child = "equity.token_awards." + key
                rows.append(
                    row(
                        child,
                        label,
                        awards[key],
                        aggregation="last",
                        parent="equity.token_awards",
                        depth=2,
                    )
                )
                terms.append((child, 1))
        else:
            child = "equity.token_awards.other"
            rows.append(
                row(
                    child,
                    "Other own-token awards",
                    known(reason="No reviewed own-token award sources"),
                    aggregation="last",
                    parent="equity.token_awards",
                    depth=2,
                )
            )
            terms.append((child, 1))
        subtotal(rows, "equity.token_awards", "Prime tokens awarded", terms)
        equity_terms.append("equity.token_awards")
    subtotal(
        rows,
        "equity.total",
        "Total equity",
        [(k, 1) for k in equity_terms],
        aggregation="last",
        kind="subtotal",
    )
    subtotal(
        rows,
        "liabilities_equity.total",
        "Total liabilities and equity",
        [("liabilities.total", 1), ("equity.total", 1)],
        aggregation="last",
        kind="total",
    )
    subtotal(
        rows,
        "balance-gap",
        "Assets less liabilities and equity",
        [("assets.total", 1), ("liabilities_equity.total", -1)],
        aggregation="last",
    )
    return rows


def build(
    cutoff,
    config,
    base,
    raw,
    evidence,
    expense,
    debt,
    *,
    stocks=None,
    capital=None,
    income_sources=None,
    native_months=None,
    sky_direct_assets=None,
    prior_balance=None,
):
    if (
        base.get("prime") != config["prime"]
        or base.get("as_of") != str(cutoff)
        or evidence.get("cutoff") != str(cutoff)
    ):
        raise ValueError("Entity source prime/cutoff differs")
    if raw is not None and (
        raw.get("prime_id") != config["prime"] or raw.get("period", {}).get("end") != str(cutoff)
    ):
        raise ValueError("Raw closing source prime/cutoff differs")
    income, expense_ref = income_rows(base, cutoff, config, expense, income_sources, native_months)
    payments = json.loads(
        files(__package__).joinpath(config["prime"] + "-payments.json").read_text()
    )
    cash, events, coverage = cash_rows(
        evidence, income, config, payments, (native_months or {}).get(str(cutoff)[:7])
    )
    cumulative = []
    income_by_month = {}
    import calendar

    for m in range(1, cutoff.month + 1):
        end = min(date(cutoff.year, m, calendar.monthrange(cutoff.year, m)[1]), cutoff)
        older, _ = income_rows(base, end, config, expense, income_sources, native_months)
        income_by_month[str(end)[:7]] = older
        cell = next(r["metric"] for r in older if r["id"] == "statement.net_income")
        if cell.get("applicability") != "not_applicable":
            cumulative.append(cell)
    balance = balance_rows(
        raw,
        base,
        cutoff,
        cash,
        config,
        debt,
        combine(cumulative),
        stocks or {},
        capital,
        sky_direct_assets,
        income_by_month=income_by_month,
    )
    if config["prime"] == "grove":
        from .grove_balance import rows as grove_balance

        balance = grove_balance(
            balance,
            cutoff,
            config,
            evidence,
            cash,
            expense,
            stocks,
            (native_months or {}).get(str(cutoff)[:7], {}).get("grove_balance"),
            prior_balance,
        )
    if config["prime"] == "skybase" and native_months:
        from .native_ledger import skybase_balance

        balance = skybase_balance(balance, income_by_month, native_months, cutoff, config)
    if config["prime"] == "keel" and native_months:
        from .keel_ledger import balance as keel_balance

        balance = keel_balance(balance, income_by_month, native_months, cutoff, config)
    income_period = next((p for p in base.get("periods", []) if p["key"] == str(cutoff)[:7]), {})
    income_cutoff = income_period.get("actual_cutoff")
    monthly = config.get("monthly_income", {}).get(str(cutoff)[:7])
    if monthly and monthly["cutoff"] <= str(cutoff):
        income_cutoff = monthly["cutoff"]
    if income_cutoff is None:
        dated = [
            c.get("period_end")
            for r in base["lines"]
            for key, c in r.get("values", {}).items()
            if key == str(cutoff)[:7] and amount(c) is not None and c.get("period_end")
        ]
        income_cutoff = max(dated, default=str(cutoff))
    result = dict(
        schema_version="entity-month.v1",
        prime=config["prime"],
        cutoff=str(cutoff),
        policy_version=config["policy"],
        configuration_revision=config["revision"],
        income=income,
        cash=cash,
        balance=balance,
        coverage=coverage,
        events=events,
        event_digest=digest(events),
        cash_evidence=evidence,
        source_cutoffs=dict(income=income_cutoff, cash=str(cutoff), balance=str(cutoff)),
        closing_positions=stocks or {},
        native_positions=(native_months or {}).get(str(cutoff)[:7]),
        sources=dict(
            income_selection=base["selection"],
            income_hash=base["report_hash"],
            raw_revision=(raw or {}).get("_revision_id"),
            raw_income_revisions={k: v["_revision_id"] for k, v in (income_sources or {}).items()},
            expense_revision=expense_ref,
            native_position_revisions={k: digest(v) for k, v in (native_months or {}).items()},
            payment_registry=digest(payments),
        ),
        limitations=config["limitations"],
    )
    if config.get("business_model"):
        result["business_model"] = config["business_model"]
    if config["prime"] in {"grove", "obex", "skybase"}:
        opening = next(r["metric"] for r in balance if r["id"] == "equity.retained")
        if opening["status"] != "available":
            result["balance_publication_blocked"] = True
    if config.get("monthly_income_revision"):
        result["sources"]["monthly_income_revision"] = config["monthly_income_revision"]
    if prior_balance:
        result["sources"]["prior_balance_revision"] = prior_balance["revision"]
    if config.get("direct_gar"):
        result["sources"]["gar_sources"] = config["gar_sources"]
    apply_statement_lifecycle(result, config)
    return validate_month(result)


def apply_statement_lifecycle(document, config):
    """Apply the opening boundary to generated or replayed statement rows."""
    opening = config.get("opening_cutoff")
    if opening:
        cutoff = document["cutoff"]
        for family in ("income", "cash", "balance"):
            before = cutoff < opening if family == "balance" else cutoff <= opening
            if before:
                for spec in document[family]:
                    spec["metric"] = inactive("Before the configured statement lifecycle")
                    spec.pop("components", None)
