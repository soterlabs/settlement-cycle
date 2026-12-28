"""November review: net pass-through ETH principal FX, retain interest and own gains.

Retained v3.10 selections keep their original presentation and recognition.
Raw price revaluation metrics remain auditable; this policy removes paired
Savings principal translation from gross income/funding, not genuine yield.
"""
from copy import deepcopy

from .statement_rollups import combine


def prepare(statement, supplements=()):
    if 'review_policy' in statement:
        raise ValueError('Spark review policy has already been applied')
    lookup = {row['id']: row for row in statement['lines']}
    for cell in lookup['expenses.compensation.spk']['values'].values():
        if cell.get('value') is not None:
            cell['source_refs'] = [statement['expense_input_revision']]
    old = lookup['gains.eth_weth']
    free = deepcopy(old)
    free.update(id='revaluation.free_eth', label='Spark-owned ETH / WETH gains')
    statement['lines'].append(free)
    retained = dict(id='revaluation.retained_reserves', label='Net Spark-owned reserve gains',
                    aggregation='subtotal', components=[
                        dict(id='revaluation.alm_assets', sign=1),
                        dict(id='revaluation.savings_liabilities', sign=1)], values={})
    statement['lines'].append(retained)
    other = dict(id='gains.other_reserves', label='Other treasury reserve gains', aggregation='subtotal',
                 components=[dict(id='revaluation.ops_reserves', sign=1)],
                 values={})
    statement['lines'].append(other)
    old.update(aggregation='subtotal', components=[dict(id=free['id'], sign=1), dict(id=retained['id'], sign=1)])
    lookup['gains.sparklend_nonstable']['include_in_income'] = False
    lookup['gains.sparklend_nonstable']['statement_hidden'] = True
    lookup['funding.savings.revaluation']['statement_hidden'] = True
    lookup['funding.savings.revaluation']['include_in_income'] = False
    lookup['revaluation.savings_liabilities']['funding_component'] = False
    lookup['rewards.unattributed_sparklend_receipts']['statement_hidden'] = True
    funding = lookup['funding.savings']
    funding['components'] = [c for c in funding['components'] if c['id'] != 'funding.savings.revaluation']
    reviewed_eth = {saved['cutoff'][:7] for saved in supplements if saved
                    and 'eth_usd' in saved['document'].get('reserve_replay', {})}
    for period in statement['periods']:
        month = period['key']
        retained['values'][month] = combine([(c['id'], c['sign'], lookup[c['id']]['values'][month]) for c in retained['components']])
        other['values'][month] = combine([('revaluation.ops_reserves', 1, lookup['revaluation.ops_reserves']['values'][month])])
        # D-121 and D-191 exclude the Savings ETH vault and its deployed WETH
        # from FX gains. Keep both underlying FX series and their net for audit.
        parts = [(free['id'], 1, free['values'][month])]
        if month not in reviewed_eth:
            parts.append((retained['id'], 1, retained['values'][month]))
        old['values'][month] = combine(parts)
        if month in reviewed_eth:
            old['values'][month]['component_ids'] = [free['id']]
        funding['values'][month] = combine([(c['id'], c['sign'], lookup[c['id']]['values'][month]) for c in funding['components']])
        if period['state'] == 'future':
            for row in (retained, old, funding, other):
                row['values'][month].update(status='future', value=None, known_value=None)
    statement['pending_expense_inputs'] = [r for r in statement.get('pending_expense_inputs', [])
        if any(p['state'] != 'future' and lookup[r['id']]['values'][p['key']].get('value') is None
               for p in statement['periods'])]
    statement['spark_sde_cash'] = [dict(month=p['key'], through=saved['cutoff'], source_ref=saved['revision_id'],
        **deepcopy(saved['document'].get('sde_cash', {'status': 'unavailable', 'entries': [], 'errors': {'source': 'SDE liquidity principal not published'}})))
        for p, saved in zip(statement['periods'], supplements, strict=True) if saved]
    for proof in statement['spark_sde_cash']:
        expected = next(p['expected_cutoff'] for p in statement['periods'] if p['key'] == proof['month'])
        if proof['through'] != expected:
            proof['status'] = 'partial'
            proof.setdefault('errors', {})['cutoff'] = 'Retained principal source stops before the selected cutoff'
    issuer_periods = [dict(month=p["key"], through=saved["cutoff"], source_ref=saved["revision_id"], programs={key: {field: raw[field] for field in ("status", "basis", "opening_receivable_usd", "closing_receivable_usd", "payment_digest") if field in raw} for key, raw in saved["document"].get("issuer_income", {}).items()})
        for p, saved in zip(statement["periods"], supplements, strict=True) if saved]
    if any(raw.get("basis") == "issuer_observed_payment_period_daily_accrual.v1"
           for p in issuer_periods for raw in p["programs"].values()):
        statement["issuer_periods"] = issuer_periods
    if "issuer_periods" in statement:
        from .financial import metric
        from .msc_gross_ledger import manifest
        from .verification import digest
        policy_hash = digest(manifest("v2"))
        charge = dict(id="funding.sky.duplicate_settlement_charge", label="Unrefunded duplicate settlement charge", aggregation="leaf", values={})
        new_months = {p["month"] for p in issuer_periods if any(raw.get("basis") == "issuer_observed_payment_period_daily_accrual.v1" for raw in p["programs"].values())}
        for p in statement["periods"]:
            month = p["key"]
            value = "220837" if month == "2026-05" and (p.get("expected_cutoff") or "") >= "2026-05-31" else "0"
            cell = metric(value if month in new_months else None, basis="approved_D258_duplicate_charge_by_earning_month", source_paths=["accounting-reference:D-258", policy_hash])
            if p["state"] == "future":
                cell.update(value=None, known_value=None, status="future")
            charge["values"][month] = cell
        statement["lines"].append(charge)
        funding = lookup["funding.sky.net"]
        funding["components"].append(dict(id=charge["id"], sign=1))
        for p in statement["periods"]:
            month = p["key"]
            funding["values"][month] = combine([("existing_funding", 1, funding["values"][month]), (charge["id"], 1, charge["values"][month])])
            if p["state"] == "future":
                funding["values"][month].update(value=None, known_value=None, status="future")
    apply_funding_correction(statement, lookup, supplements)
    apply_rerun_exclusion(statement, lookup)
    apply_sheet_other_income(statement)
    apply_sheet_allocations(statement)
    if any(row['id'].startswith('fees.curator.') for row in statement['lines']):
        from .spark_curator_attribution import apply as attribute_fees
        attribute_fees(statement, supplements)
    # Only newly retained sources opt into this component; older pinned
    # selections keep their prior shape and amounts.
    if any(saved and "sky_staking" in saved["document"] for saved in supplements):
        from .financial import metric
        from .financial_spark import saved_component
        row = dict(id="investment.sky_staking", label="SKY staking rewards",
                   family="SKY staking", aggregation="leaf", values={})
        statement["sky_staking_cash_receipts"] = []
        for period, saved in zip(statement["periods"], supplements, strict=True):
            month = period["key"]
            raw = saved["document"].get("sky_staking", {}) if saved else {}
            row["values"][month] = (
                {**metric(reason="future_period"), "status": "future"}
                if period["state"] == "future" else
                saved_component(raw, "value", saved, recognition="receipt", expected=period["expected_cutoff"])
                if saved else metric(reason="staking_receipts_not_published"))
            if saved and raw.get("status") in ("available", "partial") and saved["cutoff"] == period["expected_cutoff"]:
                statement["sky_staking_cash_receipts"].extend(
                    dict(receipt, month=month, source_ref=saved["revision_id"])
                    for receipt in raw.get("receipts", []))
        statement["lines"].append(row)
    if any(saved and "steakhouse" in saved["document"] for saved in supplements):
        from .financial import metric
        from .financial_spark import saved_component
        row = dict(id="investment.steakhouse_usdc", label="3F x Steakhouse USDC",
                   family="Morpho vaults", aggregation="leaf", values={})
        statement["steakhouse_cash_events"] = []
        for period, saved in zip(statement["periods"], supplements, strict=True):
            raw = saved["document"].get("steakhouse", {}) if saved else {}
            row["values"][period["key"]] = (
                {**metric(reason="future_period"), "status": "future"}
                if period["state"] == "future" else
                saved_component(raw, "value", saved, recognition="accrual", expected=period["expected_cutoff"])
                if saved else metric(reason="steakhouse_accrual_not_published"))
            if saved and raw.get("status") in ("available", "partial") and saved["cutoff"] == period["expected_cutoff"]:
                statement["steakhouse_cash_events"].extend(
                    dict(cash, month=period["key"], source_ref=saved["revision_id"])
                    for cash in raw.get("cash_events", []))
        statement["lines"].append(row)
    if any(saved and "anchorage_receipt_interest" in saved["document"] for saved in supplements):
        from .financial import metric

        # The retained source reports the remaining Anchorage payments.
        # This exact remittance was entirely booked as principal in MSC.
        for p, saved in zip(statement["periods"], supplements, strict=True):
            raw = saved["document"].get("anchorage_receipt_interest") if saved else None
            if raw and p["state"] != "future":
                month = p["key"]
                cells = lookup["investment.anchorage"]["values"]
                original = cells[month]
                correction = metric(raw["value"], basis=raw["basis"], source_paths=raw["source_paths"])
                correction["recognition"] = "receipt"
                updated = combine([
                    ("other_anchorage_interest", 1, original),
                    ("reviewed_remittance_interest", 1, correction),
                ])
                cells[month] = {
                    **original, "status": updated["status"],
                    "value": updated["value"], "known_value": updated["known_value"],
                    "source_paths": [*original["source_paths"], *raw["source_paths"]],
                }
    attach_receipt_and_conversion_rows(statement, supplements)
    attach_susds_evidence(statement, lookup, supplements)
    for period, saved in zip(statement["periods"], supplements):
        if not saved or saved["cutoff"] != period["expected_cutoff"]:
            continue
        month = period["key"]
        for venue, evidence in saved["document"].get("indexed_supply", {}).items():
            key = "investment.venue." + venue
            cell = lookup[key]["values"][month]
            cell.update(
                value=evidence["value"], known_value=None, status="available", reason=None,
                basis="scaled_position_event_replay_net_of_principal", quality="supported",
                source_ref=saved["revision_id"], source_paths=[evidence["source"], evidence["sha256"]],
            )
            for row in statement["lines"]:
                terms = row.get("components") or []
                if row["id"].startswith("investment.sparklend.") and any(t["id"] == key for t in terms):
                    row["values"][month] = {
                        **combine([(t["id"], t["sign"], lookup[t["id"]]["values"][month]) for t in terms]),
                        "component_ids": [t["id"] for t in terms],
                    }
    if any(saved and "launch_liquidity" in saved["document"] for saved in supplements):
        from .financial import metric
        from .financial_spark import saved_component
        statement['lines'].append(dict(id='expenses.launch_liquidity', label='Launch liquidity (net of returns)', aggregation='leaf', values={
            p['key']: ({**metric(reason='future_period'), 'status':'future'} if p['state']=='future' else
                saved_component(saved['document'].get('launch_liquidity', {}), 'value', saved, expected=p['expected_cutoff']) if saved else metric(reason='Launch liquidity not published'))
            for p,saved in zip(statement['periods'], supplements, strict=True)}))
    statement['review_policy'] = {
        'eth': 'Exclude matched Savings-funded principal FX; retain daily translated interest and residual Spark-owned reserve FX',
        'hidden_dust': 'Retained in API allocation revenue and totals; excluded only from statement rows',
    }


def attach_susds_evidence(statement, lookup, supplements):
    from .financial import metric
    from .financial_spark import saved_component
    from .spark_susds_evidence import TRANSIT

    if not any(s and s["document"].get("susds_evidence") for s in supplements):
        return
    transit = dict(id=TRANSIT, label="sUSDS in transit between ALM Proxies", family="sUSDS", aggregation="leaf", values={})
    ethereum = lookup["investment.susds.ethereum"]
    total = lookup["investment.susds"]
    total["components"].append(dict(id=TRANSIT, sign=1))
    lookup[TRANSIT] = transit
    statement["lines"].append(transit)
    for period, saved in zip(statement["periods"], supplements, strict=True):
        month = period["key"]
        if period["state"] == "future":
            transit["values"][month] = {**metric(reason="future_period"), "status": "future"}
            continue
        evidence = saved["document"].get("susds_evidence") if saved else None
        neutral = {"status": "available", "value": "0", "basis": "No reviewed historical sUSDS adjustment selected"}
        cell = (
            saved_component(evidence or neutral, "value", saved, recognition="accrual",
                            expected=period["expected_cutoff"])
            if saved else metric(reason="No sUSDS publication selected")
        )
        if evidence:
            cell["source_paths"] += evidence["source_paths"]
        if evidence and month == "2026-04":
            old = ethereum["values"][month]
            adjusted = combine([("sUSDS_share_yield", 1, old), ("verified_Curve_execution_result", 1, cell)])
            ethereum["values"][month] = {
                **old, "value": adjusted["value"], "known_value": adjusted["known_value"],
                "status": adjusted["status"], "source_paths": [*old["source_paths"], *cell["source_paths"]],
            }
            cell = saved_component(neutral, "value", saved, recognition="accrual",
                                   expected=period["expected_cutoff"])
        transit["values"][month] = cell
        total["values"][month] = combine([
            (c["id"], c["sign"], lookup[c["id"]]["values"][month])
            for c in total["components"]
        ])


def attach_receipt_and_conversion_rows(statement, supplements):
    from .financial import metric
    from .financial_spark import saved_component
    from .spark_maple_direct import METRIC as maple_direct
    from .spark_rlusd_conversion import METRIC as rlusd_conversion

    variants = (
        ("maple_direct_receipt", maple_direct, "Maple payments to the ALM", "Maple", "receipt"),
        ("rlusd_conversion", rlusd_conversion, "RLUSD conversion result", "RLUSD", "investment_return"),
    )
    for source, key, label, family, recognition in variants:
        if not any(saved and source in saved["document"] for saved in supplements):
            continue
        row = dict(id=key, label=label, family=family, aggregation="leaf", values={})
        for period, saved in zip(statement["periods"], supplements, strict=True):
            raw = saved["document"].get(source) if saved else None
            if period["state"] == "future":
                cell = {**metric(reason="future_period"), "status": "future"}
            elif saved:
                cell = saved_component(
                    raw or {"status": "available", "value": "0", "basis": "Outside reviewed adjustment scope"},
                    "value", saved, recognition=recognition, expected=period["expected_cutoff"],
                )
                if raw:
                    cell["source_paths"] += raw["source_paths"]
            else:
                cell = metric(reason="Reviewed allocation adjustment source unavailable")
            row["values"][period["key"]] = cell
        statement["lines"].append(row)


def apply_funding_correction(statement, lookup, supplements):
    from .financial import metric
    from .financial_spark import saved_component

    if not any(row and row["document"].get("sky_funding_reconciliation_iv") for row in supplements):
        return
    funding = lookup["funding.sky.net"]
    row = {
        "id": "audit.funding.sky.reconciliation_iv",
        "label": "Reconciliation IV funding correction",
        "aggregation": "leaf",
        "values": {},
    }
    for period, saved in zip(statement["periods"], supplements, strict=True):
        month = period["key"]
        raw = saved["document"].get("sky_funding_reconciliation_iv") if saved else None
        if raw and saved["cutoff"] == period["expected_cutoff"]:
            correction = saved_component(
                raw, "value", saved, recognition="accrual", expected=period["expected_cutoff"]
            )
            funding["values"][month] = combine([
                ("existing_funding", 1, funding["values"][month]),
                (row["id"], 1, correction),
            ])
        elif period["state"] == "future":
            correction = {**metric(reason="future_period"), "status": "future"}
        elif saved:
            correction = saved_component(
                {"status": "available", "value": "0", "basis": "No Reconciliation IV entry selected"},
                "value", saved, expected=period["expected_cutoff"],
            )
        else:
            correction = metric(reason="no Reconciliation IV entry selected")
        row["values"][month] = correction
    funding["components"].append({"id": row["id"], "sign": 1})
    statement["lines"].append(row)


def apply_rerun_exclusion(statement, lookup):
    from .financial import metric
    from .sky_rerun_exclusions import DECISION, applies, months, policy_hash

    if not applies(statement.get("as_of", "")):
        return
    excluded = months("spark")
    row = dict(id="funding.sky.rerun_after_settlement", label="Re-run after settlement, left out",
               aggregation="leaf", values={})
    funding = lookup["funding.sky.net"]
    for period in statement["periods"]:
        month = period["key"]
        if period["state"] == "future":
            row["values"][month] = {**metric(reason="future_period"), "status": "future"}
            continue
        row["values"][month] = metric(excluded.get(month, 0), basis="approved_D291_rerun_excluded_by_earning_month",
                                      source_paths=[DECISION, policy_hash()])
        funding["values"][month] = combine([("existing_funding", 1, funding["values"][month]),
                                            (row["id"], 1, row["values"][month])])
    funding["components"].append(dict(id=row["id"], sign=1))
    statement["lines"].append(row)


def apply_sheet_other_income(statement):
    """D-259, D-284/D-297, D-028/D-308 and D-239 (``sheet_other_income``)."""
    from . import sheet_other_income as other
    from .financial import metric
    from .sky_rerun_exclusions import applies

    if not applies(statement.get("as_of", "")):
        return
    evidence = other.policy_hash()
    lookup = {row["id"]: row for row in statement["lines"]}  # with the lines prepare added

    def leaf(line_id, label, amounts, decision, recognition="accrual", **extra):
        row = dict(id=line_id, label=label, aggregation="leaf", values={}, **extra)
        for period in statement["periods"]:
            month = period["key"]
            if period["state"] == "future":
                row["values"][month] = {**metric(reason="future_period"), "status": "future"}
                continue
            if month > other.through():
                row["values"][month] = metric(reason=other.BEYOND)
                continue
            cell = metric(amounts.get(month, 0), basis="approved_sheet_other_income_by_month",
                          source_paths=["accounting-reference:" + decision, evidence])
            cell["recognition"] = recognition
            row["values"][month] = cell
        statement["lines"].append(row)
        lookup[line_id] = row
        return row

    decisions = {"unidentified_receipts": "D-259", "stablecoin_swaps": "D-284", "other_interest": "D-028"}
    for key, (line_id, label, recognition) in other.LINES.items():
        # Non-interest income takes every line marked as unallocated income (statement_rollups).
        leaf(line_id, label, other.months("spark", key), decisions[key], recognition,
             unallocated_fee_income=True)
    # D-308: the interest on swept fee tokens over non-stable assets is Other interest income; only
    # their price change stays in the reserve gains.
    interest = other.parts("spark", other.INTEREST_IN_NONSTABLE)
    moved = leaf("revaluation.ops_reserves_interest", "Interest on swept fee tokens, in Other interest income",
                 {month: -value for month, value in interest.items()}, "D-308")
    reserves = lookup["gains.other_reserves"]
    reserves["components"].append(dict(id=moved["id"], sign=1))
    # D-239: Savings ETH, net (the vault's ETH less what it owes depositors) is a gain every month.
    eth = lookup["gains.eth_weth"]
    for period in statement["periods"]:
        month = period["key"]
        if period["state"] == "future":
            continue
        reserves["values"][month] = combine([(c["id"], c["sign"], lookup[c["id"]]["values"][month])
                                             for c in reserves["components"]])
        eth["values"][month] = combine([(c["id"], c["sign"], lookup[c["id"]]["values"][month])
                                        for c in eth["components"]])


def apply_sheet_allocations(statement):
    """D-047, D-056 and D-063: allocation revenue the Sheet books and the engine does not measure
    (``sheet_allocations``). Each is an ``investment.`` leaf, so the rollup adds it to its family and
    to Allocation revenue."""
    from . import sheet_allocations as sheet
    from .financial import metric
    from .sky_rerun_exclusions import applies

    if not applies(statement.get("as_of", "")):
        return
    evidence = sheet.policy_hash()
    for spec in sheet.income().values():
        amounts = sheet.months(spec)
        row = dict(id=spec["line"], label=spec["label"], family=spec["family"], aggregation="leaf", values={})
        for period in statement["periods"]:
            month = period["key"]
            if period["state"] == "future":
                row["values"][month] = {**metric(reason="future_period"), "status": "future"}
                continue
            row["values"][month] = metric(
                amounts.get(month, 0), basis=sheet.BASIS,
                source_paths=["accounting-reference:" + spec["decision"], evidence],
            ) if month <= sheet.through() else metric(reason=sheet.BEYOND)
        statement["lines"].append(row)


def _after_descendants(rows, host):
    """The index just past ``host`` and every row under it."""
    under, at = {host["id"]}, rows.index(host) + 1
    while at < len(rows) and rows[at].get("parent") in under:
        under.add(rows[at]["id"])
        at += 1
    return at


def sheet_allocation_rows(statement, rows):
    from . import sheet_allocations as sheet

    ids = {line["id"] for line in statement["lines"]}
    specs = sheet.income()
    placed = [
        (specs["susdc"], "investment.susds", "sibling"),
        (specs["xlayer_morpho"], "statement.family.morpho_vaults", "child"),
        (specs["uniswap_usdt_usds"], "investment.amm.uniswap_v4.usdt_usds", "sibling"),
    ]
    for spec, anchor, how in placed:
        if spec["line"] not in ids:
            continue
        host = next(row for row in rows if row.get("metric_id") == anchor)
        parent = host if how == "child" else next(row for row in rows if row["id"] == host["parent"])
        rows.insert(_after_descendants(rows, host), dict(
            id=spec["line"], label=spec["label"], parent=parent["id"], depth=parent["depth"] + 1,
            kind=None, metric_id=spec["line"]))


def presentation(statement):
    hidden = {row['id'] for row in statement['lines'] if row.get('statement_hidden')}
    rows = statement.get('statement_rows', [])
    group = 'statement.family.other_reviewed_vaults'
    remove = {row['id'] for row in rows if row.get('metric_id') in hidden or row['id'] == group or row.get('parent') == group}
    while True:
        children = {row['id'] for row in rows if row.get('parent') in remove}
        if children <= remove:
            break
        remove.update(children)
    rows = [row for row in rows if row['id'] not in remove]
    if not any(row.get('metric_id') == 'gains.other_reserves' for row in rows):
        host = next(row for row in rows if row.get('metric_id') == 'statement.gains')
        rows.insert(rows.index(host) + 1, dict(id='gains.other_reserves', label='Other treasury reserve gains',
            parent=host['id'], depth=host['depth'] + 1, kind=None, metric_id='gains.other_reserves'))
    if any(row["id"] == "investment.sky_staking" for row in statement["lines"]):
        host = next(row for row in rows if row.get("metric_id") == "statement.interest")
        rows.insert(rows.index(host) + 1, dict(id="investment.sky_staking", label="SKY staking rewards",
            parent=host["id"], depth=host["depth"] + 1, kind=None, metric_id="investment.sky_staking"))
    if any(row["id"] == "investment.steakhouse_usdc" for row in statement["lines"]):
        host = next(row for row in rows if row.get("metric_id") == "statement.family.morpho_vaults")
        rows.insert(rows.index(host) + 1, dict(id="investment.steakhouse_usdc", label="3F x Steakhouse USDC",
            parent=host["id"], depth=host["depth"] + 1, kind=None, metric_id="investment.steakhouse_usdc"))
    from .spark_maple_direct import METRIC as maple_direct

    if any(row["id"] == maple_direct for row in statement["lines"]):
        host = next(row for row in rows if row.get("metric_id") == "statement.family.maple")
        rows.insert(rows.index(host) + 1, dict(id=maple_direct, label="Maple payments to the ALM",
            parent=host["id"], depth=host["depth"] + 1, kind=None, metric_id=maple_direct))
    from .spark_susds_evidence import TRANSIT

    if any(row["id"] == TRANSIT for row in statement["lines"]):
        host = next(row for row in rows if row.get("metric_id") == "investment.susds")
        rows.insert(rows.index(host) + 1, dict(id=TRANSIT, label="sUSDS in transit between ALM Proxies",
            parent=host["id"], depth=host["depth"] + 1, kind=None, metric_id=TRANSIT))
    sheet_allocation_rows(statement, rows)
    if any(r['id'] == 'expenses.launch_liquidity' for r in statement['lines']):
        rows.append(dict(id='launch-liquidity', label='Launch liquidity (net of returns)', parent='other-expenses', depth=2, kind=None, metric_id='expenses.launch_liquidity'))
    statement['statement_rows'] = rows
    sheet_token_rows(statement)


# The Sheet's rows under Allocation revenue for issuer rewards (accounting-reference 3f86bfc5, Spark
# income statement, L7.RLUSD.S64 and L7.PYUSD.S28): each token's row holds its issuer incentive and
# its conversion result (D-277), and no group row repeats the rewards that already have rows.
SHEET_TOKEN_ROWS = (
    ("rewards.issuer.rlusd", "investment.venue.rlusd_conversion", "statement.allocation.rlusd", "RLUSD"),
    ("rewards.issuer.pyusd", "investment.venue.pyusd_conversion", "statement.allocation.pyusd", "PYUSD"),
)
REPEATED_REWARDS_GROUP = "statement.family.allocation_rewards"


def sheet_token_rows(statement):
    """Lay out the issuer-reward rows as the Sheet does. Display only: no line's amount changes,
    and Allocation revenue keeps its components."""
    from .financial import metric
    from .statement_rollups import combine

    lines = {line["id"]: line for line in statement["lines"]}
    rows = statement.get("statement_rows") or []
    drop = {row["id"] for row in rows
            if REPEATED_REWARDS_GROUP in (row["id"], row.get("metric_id"))}
    while True:
        children = {row["id"] for row in rows if row.get("parent") in drop}
        if children <= drop:
            break
        drop |= children
    for issuer, conversion, combined, label in SHEET_TOKEN_ROWS:
        if issuer not in lines or conversion not in lines or combined in lines:
            continue
        parts = [issuer, conversion]
        values = {}
        for period in statement["periods"]:
            month = period["key"]
            if period["state"] == "future":
                values[month] = {**metric(reason="future_period"), "status": "future"}
            else:
                cells = [(key, 1, lines[key]["values"][month]) for key in parts]
                values[month] = {**combine(cells), "component_ids": parts}
        line = dict(id=combined, label=label, aggregation="subtotal",
                    components=[{"id": key, "sign": 1} for key in parts], values=values,
                    total=combine([(key, 1, lines[key]["total"]) for key in parts]))
        statement["lines"].append(line)
        drop |= {row["id"] for row in rows if row.get("metric_id") == conversion}
        for row in rows:
            if row.get("metric_id") == issuer:
                row["metric_id"] = combined
    statement["statement_rows"] = [row for row in rows if row["id"] not in drop]
