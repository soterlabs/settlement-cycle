"""Apply normalized venue facts to entity income; never consume statement tables."""

from copy import deepcopy

from ..financial_allocations import ALLOCATIONS
from ..financial_rwa import SPECS as RWA_SPECS
from .project import combine, inactive, known

ALLOCATION_REWARDS = ("rewards.lending.", "rewards.issuer.", "rewards.allocations.")


def venue_ids(config):
    result = {v.venue: "investment." + v.key for v in ALLOCATIONS.get(config["prime"], ())}
    if config["prime"] == "grove":
        result.update({v: key for v, key, *_ in RWA_SPECS})
    if config["prime"] == "obex":
        result["V1"] = "investment.maple_syrup_usdc"
    result.update(
        {
            v["venue"]: v.get("row_id", "investment." + v["key"])
            for v in config.get("income_venues", [])
        }
    )
    return result


def apply(rows, native, cutoff, config):
    """Replace venue yield and recompute dependent totals exactly once.

    Other independent reporting components retain their own source/coverage.
    Missing primitive data never falls back to a sheet or a monthly MSC venue
    profit. A total of known components remains partial when a source is absent.
    """
    from .build import row, subtotal

    if native is None:
        return rows
    if (
        native["prime"] != config["prime"]
        or native["cutoff"] != str(cutoff)
        or native.get("configuration_revision") != config["revision"]
    ):
        raise ValueError("Native income period/prime differs")
    if config["prime"] == "grove":
        from .grove_demand import apply as grove_demand

        rows = grove_demand(rows, native, cutoff, config)
    rows = deepcopy(rows)
    mapping = venue_ids(config)
    groups = {}
    labels = {}
    reward_groups = {}
    for spec in config["venues"]:
        vid = spec["id"]
        if (
            not spec.get("reporting", {}).get("enabled", True)
            or vid in config["cash_venue_ids"]
            or vid in config["noncash_venues"]
        ):
            continue
        key = mapping.get(vid, "investment.venue." + vid)
        labels[key] = spec["label"]
        if spec.get("start_date") and str(cutoff) < str(spec["start_date"]):
            continue
        fact = native["positions"].get(vid)
        groups.setdefault(key, []).append(
            deepcopy(fact["income"])
            if fact
            else known(reason="Native venue evidence not collected")
        )
        if spec["pricing_category"] in {"C", "D"}:
            reward_key = "rewards.lending." + key.removeprefix("investment.")
            reward_groups.setdefault(reward_key, []).append(
                deepcopy(fact["external_rewards"])
                if fact and fact.get("external_rewards")
                else known(reason="Native external lending rewards not collected")
            )
    lookup = {r["id"]: r for r in rows}
    for key, label in labels.items():
        cell = combine(groups[key]) if groups.get(key) else inactive("Before first allocation")
        if key in lookup:
            lookup[key]["metric"] = cell
            lookup[key].pop("components", None)
            lookup[key]["source_aggregation"] = "leaf"
        else:
            rows.append(row(key, label, cell, source_aggregation="leaf"))
    for key, values in reward_groups.items():
        if key in lookup:
            lookup[key]["metric"] = combine(values)
            lookup[key].pop("components", None)
            lookup[key]["source_aggregation"] = "leaf"
        else:
            rows.append(
                row(
                    key,
                    "External lending rewards received",
                    combine(values),
                    family="Received lending rewards",
                    source_aggregation="leaf",
                )
            )
    lookup = {r["id"]: r for r in rows}
    if "rewards.reviewed_lending" in lookup:
        subtotal(
            rows,
            "rewards.reviewed_lending",
            "External lending rewards received",
            [(key, 1) for key in reward_groups],
        )
    # Official settlement documents are evidence of the funding entitlement.
    # This is not a replay of the settlement compute engine or debt principal.
    monthly = config.get("monthly_income", {}).get(str(cutoff)[:7])
    if monthly and monthly["cutoff"] <= str(cutoff) and "funding.sky.net" in lookup:
        cell = deepcopy(monthly["metrics"].get("funding.sky.net"))
        if cell:
            cell.update(quality="supported", source_paths=[monthly["revision_id"]])
            corrections = config.get("funding_corrections", {})
            extra = corrections.get("months", {}).get(str(cutoff)[:7])
            if extra is not None:
                cell = combine(
                    [
                        cell,
                        known(extra, refs=[corrections["input_hash"], *corrections["source_refs"]]),
                    ]
                )
            lookup["funding.sky.net"]["metric"] = cell
    refresh_families(rows)

    def eligible(r):
        return r["metric"].get("applicability") != "not_applicable"

    terms = [
        (r["id"], 1)
        for r in rows
        if eligible(r)
        and r.get("source_aggregation") == "leaf"
        and (
            r["id"].startswith("investment.")
            or r["id"].startswith(ALLOCATION_REWARDS)
        )
    ]
    interest = (
        "statement.investment_income"
        if "statement.investment_income" in lookup
        else "statement.interest"
    )
    subtotal(rows, interest, "Allocation revenue", terms)
    funding = (
        "statement.cost_of_capital"
        if "statement.cost_of_capital" in lookup
        else "statement.funding"
    )
    if "funding.sky.net" in lookup:
        costs = [("funding.sky.net", 1)]
        if config.get("funding_scope") == ["sky"]:
            if "funding.savings" in lookup:
                lookup["funding.savings"]["metric"] = known("0", refs=[config["revision"]])
        elif "funding.savings" in lookup:
            costs.append(("funding.savings", 1))
        elif config["prime"] not in {"obex", "osero"}:
            rows.append(
                row(
                    "unclassified.other_funding",
                    "Other funding costs",
                    known(reason="Independent funding inventory incomplete"),
                )
            ) if "unclassified.other_funding" not in lookup else None
            costs.append(("unclassified.other_funding", 1))
        subtotal(rows, funding, "Cost of capital", costs)
    unidentified_receipts(rows, cutoff, config)
    net = (
        "statement.net_interest_income"
        if "statement.net_interest_income" in lookup
        else "statement.net_interest"
    )
    subtotal(rows, net, "Net interest income", [(interest, 1), (funding, -1)])
    subtotal(
        rows,
        "statement.net_revenue",
        "Total net revenue",
        [("statement.noninterest_income", 1), (net, 1)],
    )
    if "statement.noninterest_expense" in lookup:
        subtotal(
            rows,
            "statement.net_income",
            "Net income",
            [("statement.net_revenue", 1), ("statement.noninterest_expense", -1)],
        )
    return rows


def unidentified_receipts(rows, cutoff, config):
    """D-259: stablecoins from outside senders not identified, Other income in the month received."""
    from .. import sheet_other_income as other
    from .build import row

    amounts = other.months(config["prime"], "unidentified_receipts")
    if not amounts:
        return
    cells = {r["id"]: r for r in rows}
    if "statement.noninterest_income" not in cells:
        raise ValueError("Unidentified receipts need the noninterest income line")
    key, label, _ = other.LINES["unidentified_receipts"]
    month = str(cutoff)[:7]
    cell = known(
        amounts.get(month, 0) if month <= other.through() else None,
        recognition="receipt",
        reason=other.BEYOND,
        refs=["accounting-reference:D-259", other.policy_hash()],
    )
    cell["basis"] = "approved_sheet_other_income_by_month"
    rows.append(row(key, label, cell, source_aggregation="leaf"))
    income = cells["statement.noninterest_income"]
    income["metric"] = combine([income["metric"], cell])
    if income.get("components"):
        income["components"].append(dict(id=key, sign=1))


def refresh_families(rows):
    """Refresh display-only subtotals from their own leaves."""
    from .build import subtotal

    for r in rows:
        key = r["id"]
        if not key.startswith("statement.family."):
            continue
        if key == "statement.family.allocation_rewards":
            members = [
                x["id"]
                for x in rows
                if x["id"].startswith(ALLOCATION_REWARDS)
                and x.get("source_aggregation") == "leaf"
                and x["metric"].get("applicability") != "not_applicable"
            ]
        elif family := r.get("family"):
            members = [
                x["id"]
                for x in rows
                if x.get("family") == family and x.get("source_aggregation") == "leaf"
            ]
        else:
            continue
        subtotal(rows, key, r["label"], [(member, 1) for member in members])


def apply_demand(rows, native, cutoff, config):
    """The March catch-up is earned in source-weighted periods, never on receipt."""
    if config["prime"] != "skybase":
        return rows
    native = native or {}
    if native and (
        native.get("prime") != config["prime"]
        or native.get("cutoff") != str(cutoff)
        or native.get("configuration_revision") != config["revision"]
    ):
        raise ValueError("Native demand scope/period/configuration differs")
    from .direct_dr import earned

    rows = deepcopy(rows)
    cells = {r["id"]: r for r in rows}
    fact = native.get("direct_dr")
    extra = (
        earned(cutoff, fact)
        if fact
        else known("0", refs=["policy:referral-catchup-earning-window-ends-2026-01"])
        if str(cutoff)[:7] > "2026-01"
        else known(reason="Native referral catch-up evidence unavailable")
    )
    correction = native.get("dr_correction")
    month = str(cutoff)[:7]
    if "2026-02" <= month <= "2026-06":
        from calendar import monthrange

        corrected = (
            known(
                correction["by_month"][month],
                quality="estimate",
                refs=[correction["evidence_hash"]],
            )
            if correction and cutoff.day == monthrange(cutoff.year, cutoff.month)[1]
            else known(reason="Earned-month DR correction evidence unavailable")
        )
        extra = combine([extra, corrected])
    cells["demand.distribution_rewards"]["metric"] = combine(
        [cells["demand.distribution_rewards"]["metric"], extra]
    )
    # The published total is independently rounded; preserve that tiny bridge.
    for key in (
        "demand.total",
        "statement.demand",
        "statement.noninterest_income",
        "statement.net_revenue",
    ):
        cells[key]["metric"] = combine([cells[key]["metric"], extra])
    from .build import row

    gain = deepcopy(
        native.get("treasury", {}).get("gains")
        or known(reason="Native Pendle inventory/value evidence unavailable")
    )
    rows.append(row("statement.gains", "Net gains on non-stable assets", gain))
    for key in ("statement.noninterest_income", "statement.net_revenue"):
        cells[key]["metric"] = combine([cells[key]["metric"], gain])
    return rows


def apply_expenses(rows, native, cutoff, config):
    """Apply primary expense awards and the DSM cash-incentive rule once."""
    if config.get("contributor_grant"):
        from .grants import expenses as grant_expenses

        rows = grant_expenses(rows, cutoff, config)
    if config.get("launch_penalties"):
        from .grove_penalty import expenses as penalty_expenses

        rows = penalty_expenses(rows, cutoff, config)
    if config["prime"] != "skybase" or native is None:
        return rows
    import json
    from decimal import Decimal
    from importlib.resources import files

    from ..verification import digest
    from .build import row, subtotal

    rows = deepcopy(rows)
    cells = {r["id"]: r for r in rows}
    awards = json.loads(
        files(__package__).joinpath("inputs", "skybase-bounty-awards.json").read_text()
    )
    if awards["prime"] != "skybase" or awards["schema_version"] != "authored-bounty-awards.v1":
        raise ValueError("Award scope differs")
    value = sum(
        (
            Decimal(str(r["amount"]))
            for r in awards["records"]
            if r["confirmed"][:7] == str(cutoff)[:7]
        ),
        Decimal(0),
    )
    bounty = known(value, quality="estimate", refs=[digest(awards)])
    rows.append(
        row(
            "expenses.bounties",
            "Bug bounties",
            bounty,
            parent="expenses.operating",
            depth=2,
            source_aggregation="leaf",
        )
    )
    operating = combine([cells["expenses.operating"]["metric"], bounty])
    cells["expenses.operating"]["metric"] = operating
    cell = deepcopy(
        native.get("treasury", {}).get("stablecoin_incentives")
        or known(reason="Native DSM incentive evidence unavailable")
    )
    cells["expenses.stablecoin"]["metric"] = cell
    subtotal(
        rows,
        "expenses.incentives",
        "Incentives expense",
        [("expenses.prime_token", 1), ("expenses.stablecoin", 1)],
    )
    subtotal(
        rows,
        "expenses.total",
        "Total noninterest expense",
        [
            (key, 1)
            for key in [
                "expenses.operating",
                "expenses.incentives",
                "expenses.distribution",
                "expenses.other",
            ]
        ],
    )
    return rows
