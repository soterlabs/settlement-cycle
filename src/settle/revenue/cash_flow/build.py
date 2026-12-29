"""Compose a frozen month from cash events and independently sourced accruals."""

import calendar
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext

from .. import financial_store, spark_reporting_store
from ..financial import statements
from ..verification import digest
from .classify import cash_metrics, collect_ledger
from .config import expenses, load
from .model import amount, metric, subtotals, total, validate


def income_report(conn, cutoff, *, review=False):
    rows = financial_store.year_rows(conn, "spark", cutoff.year, include_spark_fees=True)
    components = spark_reporting_store.year_rows(conn, cutoff.year)
    return statements(
        "spark",
        cutoff.year,
        cutoff,
        rows,
        monthly=True,
        rollups=True,
        rwa=True,
        allocation_rewards=True,
        offchain=True,
        archive=True,
        spark_income=True,
        spark_publications=components,
        spark_amms=True,
        spark_statement=True, spark_review=review,
    )


OWN_TOKEN_EXPENSES = ("expenses.prime_token", "expenses.liquidity")


def expense_inputs(month, *, reviewed=True):
    if reviewed:
        from ..reporting_expenses import snapshot

        selected = snapshot("spark", 2026)
        source, revision = selected["snapshot"], selected["revision_id"]
    else:
        source = expenses()
        revision = digest(source)
    rows = source["lines"]
    leaves = [
        r
        for r in rows
        if r["id"] != "expenses.total" and not any(c["parent"] == r["id"] for c in rows)
    ]
    if any(r["values"].get(month) is None for r in leaves):
        return None, None, None, revision
    with localcontext() as ctx:
        ctx.prec = 100
        # Own-token expenses: incentives, and SPK paid out for liquidity and listing (D-052).
        # Neither is a cash-payable cost; both are added back and credited to Prime token expenses.
        token = sum(
            (Decimal(r["values"][month]) for r in leaves if r["id"] in OWN_TOKEN_EXPENSES),
            Decimal(0),
        )
        all_costs = sum((Decimal(r["values"][month]) for r in leaves), Decimal(0))
    return all_costs, all_costs - token, token, revision


def stablecoin_incentives(month, *, reviewed=True):
    """The month's stablecoin incentives (D-145) from the expense input the statements use."""
    if reviewed:
        from ..reporting_expenses import snapshot

        source = snapshot("spark", 2026)["snapshot"]
    else:
        source = expenses()
    for row in source["lines"]:
        if row["id"] == "expenses.stablecoin":
            value = row["values"].get(month)
            return Decimal(value) if value is not None else None
    return None


def shifted(cell, delta, ref):
    """Move a cell's amount (and a partial cell's known part) by delta, keeping its evidence."""
    cell = deepcopy(cell)
    with localcontext() as ctx:
        ctx.prec = 100
        for key in ("value", "known_value"):
            if cell.get(key) is not None:
                cell[key] = str(Decimal(cell[key]) + delta)
    cell["source_paths"] = sorted({*cell.get("source_paths", []), ref})
    return cell


SKY_DIRECT_NETTED = "accounting-reference:D-043,D-172 (Sky-direct legs netted in Net change in USDS drawn)"


def sky_direct_in_usds_drawn(metrics):
    """The Sheet nets Spark's own deposits into and withdrawals from Sky-direct legs in Net change in USDS
    drawn (cash flow row 26; D-043, D-172): Sky funds them. Move the month's Sky-direct cash there and leave
    the investing row at zero. Investing falls and financing rises by the same amount; net cash does not move."""
    sky = metrics.get("sky-direct-deployments")
    if sky is None:
        return
    drawn = metrics["usds-drawn"]
    merged = total([("usds-drawn", 1, drawn), ("sky-direct-deployments", 1, sky)], reason=drawn.get("reason"))
    merged.pop("components")
    merged.pop("missing_components")
    merged["source_paths"] = sorted({*merged["source_paths"], SKY_DIRECT_NETTED})
    merged["event_count"] = drawn.get("event_count", 0) + sky.get("event_count", 0)
    merged["estimate_components"] = drawn.get("estimate_components", []) + sky.get("estimate_components", [])
    metrics["usds-drawn"] = merged
    metrics["sky-direct-deployments"] = metric(
        Decimal(0), reason="Netted in Net change in USDS drawn (accounting-reference D-043, D-172)",
        refs=[SKY_DIRECT_NETTED])


def income_metrics(metrics, income, cutoff, *, config, reviewed):
    """Income- and expense-sourced accruals of one month, before the bridge.

    Shared by the monthly build and by reviewed replays of retained months,
    so both apply the same net income, expense and receivable formulas.
    """
    month = str(cutoff)[:7]
    income_lines = {r["id"]: r for r in income["lines"]}
    period = next((p for p in income["periods"] if p["key"] == month), {})

    def source(key):
        c = deepcopy(
            income_lines.get(key, {})
            .get("values", {})
            .get(month, metric(reason="Income source is unavailable"))
        )
        if period.get("actual_cutoff") != str(cutoff):
            return metric(
                reason="Income publication cutoff differs from the cash-flow cutoff; not paired with full-month expenses"
            )
        c.setdefault("source_paths", [])
        c["source_paths"] = [
            *c["source_paths"],
            "income-report:" + income["report_hash"] + ":" + key,
        ]
        return c

    all_costs, cash_costs, spk, expense_revision = expense_inputs(month, reviewed=reviewed)
    month_end = cutoff.day == calendar.monthrange(cutoff.year, cutoff.month)[1]
    if not month_end:
        # The supplied expenses are full-month provisional figures, not daily
        # observations. Never pair them with an MTD cash/income interval.
        all_costs = cash_costs = spk = None
    earned = source("statement.net_revenue")
    cost = metric(
        all_costs,
        quality="estimate",
        recognition="accrual",
        reason="Approved provisional expense snapshot",
        refs=["expense:" + expense_revision],
    )
    # Net income is never reported as revenue minus an absent expense of zero.
    metrics["net-income"] = (
        total([("statement.net_revenue", 1, earned), ("total-expenses", -1, cost)])
        if amount(earned) is not None and all_costs is not None
        else metric(reason="Revenue or expense coverage missing")
    )
    metrics["expenses-booked"] = metric(
        cash_costs,
        quality="estimate",
        recognition="accrual",
        reason="All approved cash-payable noninterest expenses; excludes SPK and interest",
        refs=["expense:" + expense_revision],
    )
    metrics["token-incentives"] = metric(
        spk,
        quality="estimate",
        recognition="accrual",
        reason="Same SPK expense as net income, added back once",
        refs=["expense:" + expense_revision],
    )
    from ..expense_inputs import INITIAL_CONTRIBUTOR_INPUT, contributor_input
    contributor_source, contributor_revision = contributor_input(income.get("expense_input_revision", INITIAL_CONTRIBUTOR_INPUT))
    contributor = contributor_source["months"][month]
    if contributor_source.get("schedule") and "expenses.compensation.spk" in income_lines:
        value = amount(source("expenses.compensation.spk"))
        contributor = str(value) if value is not None else None
    metrics["contributor-spk"] = metric(contributor, recognition="accrual", quality="estimate",
        reason="Provisional grant-date straight-line compensation; claim transfers are not expense timing" if contributor_source.get("schedule") else "Contributor compensation from approved monthly sheet; missing values are not zero",
        refs=["contributor_compensation.json"])
    included = expenses().get("includes_contributor_compensation", False)
    if included and cash_costs is not None:
        metrics["expenses-booked"] = (metric(cash_costs - Decimal(contributor), recognition="accrual", quality="estimate",
            reason="Sheet includes SPK; cash payable expenses exclude the same noncash grant", refs=["expense:" + expense_revision])
            if contributor is not None else metric(reason="Sheet includes noncash SPK but its value is unavailable"))
    if amount(metrics["net-income"]) is not None and not included:
        base = metrics["net-income"]
        metrics["net-income"] = total([
            ("net_income_before_contributor_SPK", 1, base),
            ("contributor-spk", -1, metrics["contributor-spk"]),
        ], reason="Contributor SPK compensation awaits updated expense sheet")
    # D-145 and D-148 leave no payable. Only move matching full-month
    # amounts on both sides, otherwise the adjustment changes operating cash.
    if month_end and period.get("actual_cutoff") == str(cutoff) and cash_costs is not None:
        outside = stablecoin_incentives(month, reviewed=reviewed) or Decimal(0)
        if "expenses.launch_liquidity" in income_lines:
            launch = source("expenses.launch_liquidity")
            metrics["net-income"] = total([("before-launch", 1, metrics["net-income"]), ("launch", -1, launch)])
            metrics["expenses-booked"] = total([("before-launch", 1, metrics["expenses-booked"]), ("launch", 1, launch)])
            outside += amount(launch) or Decimal(0)
        if outside:
            ref = "accounting-reference:D-145,D-148 (outside Expenses booked and paid)"
            metrics["expenses-booked"] = shifted(metrics["expenses-booked"], -outside, ref)
            metrics["expenses-paid"] = shifted(metrics["expenses-paid"], outside, ref)
    issuer_earned = total([(key, 1, source(key)) for key in (
        "rewards.issuer.rlusd", "rewards.issuer.pyusd", "rewards.issuer.usdg")])
    metrics["issuer-rewards-noncash"] = metric(
        -amount(issuer_earned) if amount(issuer_earned) is not None else None,
        complete=issuer_earned["status"] == "available", recognition="accrual",
        quality=issuer_earned["quality"], reason="Issuer income earned in ALM allocation tokens, not cash; reverse once",
        refs=issuer_earned["source_paths"])
    gain = source("statement.gains")
    metrics["non-stable-gains"] = metric(
        -amount(gain) if amount(gain) is not None else None,
        complete=gain.get("status") == "available",
        quality=gain.get("quality", "estimate"),
        recognition="accrual",
        reason="Reverse income-statement noncash gains; broader treasury disposal bridge remains unverified",
        refs=gain.get("source_paths", []),
    )
    metrics["non-stable-transfers"] = metric(
        reason="Full-cluster weighted-average nonstable receipt/disposal cost basis not yet reconciled; no zero assumed"
    )
    treasury_receipts = total([(key, 1, source(key)) for key in (
        "fees.sparklend.nonstable", "rewards.treasury.morpho", "rewards.treasury.avax")])
    metrics["non-stable-transfers"] = metric(
        -amount(treasury_receipts) if amount(treasury_receipts) is not None else None,
        complete=treasury_receipts["status"] == "available", recognition="accrual",
        quality=treasury_receipts["quality"], reason="Reverse noncash treasury fee and reward receipts once",
        refs=treasury_receipts["source_paths"])
    savings = source("funding.savings")
    metrics["other-non-cash"] = metric(
        amount(savings),
        complete=False,
        quality=savings.get("quality", "estimate"),
        recognition="accrual",
        reason="Known depositor interest accrual add-back; other full-cluster noncash adjustments are unresolved",
        refs=savings.get("source_paths", []),
    )
    if "other_income.other_interest" in income_lines:
        # D-308: interest on swept fee tokens over non-stable assets is received in kind (row 8).
        # D-028: interest that stays in savings tokens held outside cash (row 9).
        from .. import sheet_other_income as other

        month = period["key"]
        refs = ["accounting-reference:D-308", "accounting-reference:D-028", other.policy_hash()]
        in_kind = other.parts("spark", other.INTEREST_IN_NONSTABLE).get(month, Decimal(0))
        kept = other.parts("spark", other.INTEREST_IN_POSITIONS).get(month, Decimal(0))
        if in_kind:
            metrics["non-stable-transfers"] = total([
                ("treasury-receipts", 1, metrics["non-stable-transfers"]),
                ("fee-token-interest", -1, metric(in_kind, recognition="accrual", quality="estimate", refs=refs)),
            ], reason="Reverse noncash treasury fee and reward receipts, and fee-token interest, once")
        if kept:
            # The dashboard splits this combined row back into its two components.
            refs = ["accounting-reference:D-028", other.policy_hash()]
            if amount(savings) is None:
                refs.append("savings-accrual-unavailable")
            metrics["other-non-cash"] = total([
                ("depositor-interest", 1, metrics["other-non-cash"]),
                ("savings-token-interest", -1, metric(kept, recognition="accrual", quality="estimate", refs=refs)),
            ], reason="Known depositor interest add-back less interest kept in savings tokens held outside cash")
    # Gross allocation revenue is not a Sky receivable. Use approved net
    # entitlements on the selected recognition policy; cash stays at execution.
    from .receivable import entitlement

    if config.get('msc_recognition') == 'earned_month_v2':
        from .receivable import earned_entitlement
        approved = earned_entitlement(cutoff)
    else:
        approved = entitlement(cutoff)
    metrics["earned-not-received"] = metric(
        -amount(approved) if amount(approved) is not None else None,
        complete=False,
        quality="estimate",
        recognition="accrual",
        refs=approved["source_paths"],
        reason="Known approved net MSC entitlement/true-ups; full net-income receivable bridge remains incomplete",
    )
    metrics["earned-not-received"]["approved_msc_component"] = approved
    if "investment.sky_staking" in income_lines:
        staking = source("investment.sky_staking")
        # This income is outside MSC. Reverse the recognized claim in the
        # receivable bridge, then add its authenticated cash delivery once.
        metrics["earned-not-received"] = total([
            ("approved-msc", 1, metrics["earned-not-received"]),
            ("sky-staking-income", -1, staking),
        ], reason="Approved MSC and separate SKY staking income-to-cash bridge")
        metrics["earned-not-received"]["approved_msc_component"] = approved
        metrics["earned-not-received"]["sky_staking_income_component"] = staking

    if "investment.steakhouse_usdc" in income_lines:
        accrued = source("investment.steakhouse_usdc")
        previous = metrics["earned-not-received"]
        metrics["earned-not-received"] = total([
            ("existing-income-to-cash", 1, previous),
            ("steakhouse-accrual", -1, accrued),
        ], reason="Reverse treasury vault monthly accrual; add only actual redeemed yield in operating cash")
        metrics["earned-not-received"]["approved_msc_component"] = approved
        if "sky_staking_income_component" in previous:
            metrics["earned-not-received"]["sky_staking_income_component"] = previous["sky_staking_income_component"]
        metrics["earned-not-received"]["steakhouse_income_component"] = accrued
    return dict(
        source=source,
        period=period,
        expense_revision=expense_revision,
        contributor_revision=contributor_revision,
    )


def build(evidence, income, *, config=None):
    config = config or load()
    from ..financial import SPARK_REVIEW_POLICY
    from .config import REVIEW_POLICY
    reviewed = config["policy"] == REVIEW_POLICY
    income_policy = income.get("policy_version")
    if income_policy is not None and (reviewed != (income_policy == SPARK_REVIEW_POLICY)):
        raise ValueError("Cash and income reporting policies use different accounting scopes")
    cutoff = date.fromisoformat(evidence["cutoff"])
    month = str(cutoff)[:7]
    from .evidence import validate_evidence

    validate_evidence(evidence, config)
    ledger = collect_ledger(evidence, config=config, disposals=[r for r in income.get("treasury_cash_disposals", []) if r["month"] == month], sde_principal=[r for r in income.get("spark_sde_cash", []) if r["month"] == month], income_receipts=[r for r in income.get("sky_staking_cash_receipts", []) if r["month"] == month], vault_cash=[r for r in income.get("steakhouse_cash_events", []) if r["month"] == month])
    metrics = cash_metrics(evidence, ledger, config)
    principal_policy = any(v.get("principal_only") for values in config["counterparties"].values() for v in values.values())
    if principal_policy and not any(r["month"] == month for r in income.get("spark_sde_cash", [])):
        ledger["sde_failures"].append("Reviewed SDE principal source is not published")
    if ledger.get("sde_failures"):
        observed = [e for e in ledger["entries"] if e["line_id"] == "sky-direct-deployments"]
        metrics["sky-direct-deployments"] = metric(sum((Decimal(e["amount_usd"]) for e in observed), Decimal(0)) if observed else None,
            complete=False, quality="estimate", reason="SDE principal evidence is incomplete; missing is not zero")
    sky_direct_in_usds_drawn(metrics)
    accruals = income_metrics(metrics, income, cutoff, config=config, reviewed=reviewed)
    source, period = accruals["source"], accruals["period"]
    expense_revision = accruals["expense_revision"]
    contributor_revision = accruals["contributor_revision"]


    if config.get("accounting_bridge") == "allocation-yield-and-sky-payable.v1":
        from .accounting_bridge import apply as apply_accounting_bridge
        apply_accounting_bridge(metrics, source, income, ledger, cutoff)
    subtotals(metrics)
    metrics["reconciliation-gap"] = total(
        [
            ("measured-change", 1, metrics["measured-change"]),
            ("net-cash-change", -1, metrics["net-cash-change"]),
        ]
    )
    metrics["cumulative-gap"] = metric(reason="Computed by the annual projection over monthly gaps")
    metrics["msc-receivable"] = metric(
        reason="Opening receivable plus earned less actual Sky receipts is computed by annual projection"
    )
    with localcontext() as ctx:
        ctx.prec = 100
        metrics["gross-allocation-cash"] = metric(
            sum(
                (
                    Decimal(r["amount_usd"])
                    for r in ledger["entries"]
                    if r["line_id"] == "allocation-changes"
                    or r["id"].endswith(":vault-interest")
                    or (
                        r["line_id"] == "unclassified"
                        and r["reason"].startswith("Allocation redemption")
                    )
                ),
                Decimal(0),
            )
            if amount(metrics["allocation-changes"]) is not None
            else None,
            complete=False,
            reason="Observed gross allocation cash; principal/yield attribution incomplete",
            refs=["event_ledger.gross-allocation-cash"],
        )
    summaries = [
        {
            "chain": ch,
            "events": len(s.get("events", [])),
            "status": s["status"],
            "pins": s.get("pins"),
            "balance_count": len(s.get("balances", [])),
        }
        for ch, s in sorted(evidence["chains"].items())
    ]
    entries = ledger["entries"]
    noncash_savings = []
    for vault in config['savings']:
        if not vault.get('noncash'):
            continue
        events = [r for r in ledger['savings']['events'] if r['chain']==vault['chain'] and r['vault']==vault['address']
                  and month == datetime.fromtimestamp(r['timestamp'], UTC).strftime('%Y-%m')
                  and r['owner'] not in config['wallets'][vault['chain']]]
        noncash_savings.append(dict(venue=vault['venue'], asset=vault['asset'], chain=vault['chain'], decimals=18,
            principal_in_units=str(sum((Decimal(r['principal_units']) for r in events if r['direction']==1), Decimal(0))),
            principal_out_units=str(sum((Decimal(r['principal_units']) for r in events if r['direction']==-1), Decimal(0))),
            interest_paid_units=str(sum((Decimal(r['interest_units']) for r in events if r['direction']==-1), Decimal(0))),
            status='unavailable' if vault['chain']+':'+vault['address'] in ledger['savings']['failures'] or not evidence['chains'][vault['chain']].get('events_complete',False) else 'available',
            basis='Token-unit Savings deposit/withdraw principal; excluded from stablecoin cash totals', events=events))
    document = {
        "schema_version": "cash-flow-month.v1",
        "policy_version": config["policy"],
        "prime": "spark",
        "period_start": month + "-01",
        "cutoff": str(cutoff),
        "configuration_revision": config["revision"],
        "metrics": metrics,
        **({"noncash_savings": noncash_savings} if noncash_savings else {}),
        "event_summaries": summaries,
        "event_digest": digest(summaries),
        "cash_event_digest": digest(entries),
        "cash_event_count": len(entries),
        "dependencies": {
            "income_report_hash": income["report_hash"],
            **({"issuer_period_revision": next((p["source_ref"] for p in income.get("issuer_periods", []) if p["month"] == month and p["through"] == str(cutoff)), None)} if income.get("issuer_periods") else {}),
            "accuracy_source_hash": digest(evidence.get("accuracy")),
            "income_selection": income["selection"],
            "expense_revision": expense_revision,
            "contributor_compensation_revision": contributor_revision,
            "income_actual_cutoff": period.get("actual_cutoff"),
        },
        "coverage": {
            "missing_chains": [
                ch for ch, s in evidence["chains"].items() if s["status"] == "unavailable"
            ],
            "partial_chains": [
                ch for ch, s in evidence["chains"].items() if s["status"] == "partial"
            ],
            "token_registry_gaps": ["Robinhood USDC has no reviewed token registry entry"],
            "savings_failures": ledger["savings"]["failures"],
            "unclassified_events": sum(r["line_id"] == "unclassified" for r in entries),
            "classification_complete": False,
            "sde_principal_failures": ledger.get("sde_failures", []),
            "allocation_basis_failures": ledger["allocation_failures"],
            "verified_redemptions": ledger["verified_redemptions"],
        },
        "balance_witnesses": {
            ch: {"pins": s.get("pins"), "balances": s.get("balances", [])}
            for ch, s in evidence["chains"].items()
        },
        "noncash_note": "MSC debt additions, custody transfers and noncash position movements are excluded from cash receipts. Nonstable cost basis, Sky-direct funding and bridge claims remain separately unresolved.",
    }
    if income.get("review_policy"):
        witnesses = [r for r in income.get("spark_sde_cash", []) if r["month"] == month]
        document["sde_principal_witnesses"] = witnesses
        document["dependencies"]["sde_principal_hash"] = digest(witnesses)
    return validate(document), entries
