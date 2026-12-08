"""Demand-only reporting: preserve published entitlements and exclude allocation placeholders."""

from copy import deepcopy
from decimal import Decimal

from .project import amount, combine, inactive, known


def rows(base, cutoff, config):
    month = str(cutoff)[:7]
    result = []
    monthly = config.get("monthly_income", {}).get(month)
    if monthly and monthly["cutoff"] > str(cutoff):
        monthly = None
    lookup = {r["id"]: r for r in base["lines"]}
    rules = config.get("gar_rules", {})
    gar_active = (not rules.get("from") or month >= rules["from"]) and (
        not rules.get("until") or month < rules["until"]
    )
    direct_gar = config.get("direct_gar") and month >= config["direct_gar"]["from"]
    definitions = [
        ("demand.agent_rate", "Agent rate (AR)"),
        ("demand.distribution_rewards", "Distribution rewards (DR)"),
    ]
    if config["prime"] == "skybase":
        definitions.append(("demand.gar", "Governance accessibility rewards (GAR)"))
    if monthly and not gar_active:
        gar = monthly["metrics"].get("demand.gar", {})
        if amount(gar) not in (None, 0):
            raise ValueError("Published GAR conflicts with its retired eligibility")
    for key, label in definitions:
        cell = deepcopy(
            (monthly or {}).get("metrics", {}).get(key)
            or lookup.get(key, {}).get("values", {}).get(month)
            or known()
        )
        cell.setdefault("quality", "supported")
        if monthly and key in monthly["metrics"]:
            cell.update(
                source_refs=[monthly["revision_id"]],
                period_start=month + "-01",
                period_end=monthly["cutoff"],
            )
        inactive_from = config.get("lifecycle", {}).get("distribution_rewards_inactive_from")
        if key == "demand.distribution_rewards" and inactive_from and month >= inactive_from:
            value = amount(cell)
            limit = Decimal(
                config.get("lifecycle", {}).get("post_retirement_dr_rounding_limit_usd", "0")
            )
            if value not in (None, 0):
                if (
                    config["prime"] == "keel"
                    and monthly
                    and cell["status"] == "available"
                    and abs(value) < limit
                ):
                    cell["quality"] = "estimate"
                    cell["reason"] = (
                        "Published whole-USDS settlement rounding after DR retirement; not a new programme entitlement"
                    )
                else:
                    raise ValueError("Published DR conflicts with its retired eligibility")
            else:
                cell = inactive(
                    "Distribution rewards ended; treasury agent-rate runoff remains separate"
                )
        if key == "demand.gar" and not gar_active:
            if direct_gar:
                from .gar import earned

                cell = earned(cutoff, config)
            else:
                cell = inactive("GAR is outside the configured service months")
        result.append(
            dict(
                id=key,
                label=label,
                metric=cell,
                parent=None,
                depth=0,
                kind=None,
                check=False,
                aggregation="sum",
            )
        )
    published = (monthly or {}).get("metrics", {}).get("demand.total") or lookup.get(
        "demand.total", {}
    ).get("values", {}).get(month)
    if published and published["status"] == "available":
        total = deepcopy(published)
        total.setdefault("quality", "supported")
        if monthly:
            total.update(
                source_refs=[monthly["revision_id"]],
                period_start=month + "-01",
                period_end=monthly["cutoff"],
            )
        if direct_gar:
            # The MSC demand total excludes direct GAR. Preserve its cent-rounding
            # bridge, then add GAR exactly once, in its earned month.
            total = combine([total, next(r["metric"] for r in result if r["id"] == "demand.gar")])
    else:
        total = combine(
            [r["metric"] for r in result if r["metric"].get("applicability") != "not_applicable"]
        )
    for key, label in [
        ("demand.total", "Demand-side revenue"),
        ("statement.demand", "Demand-side revenue"),
        ("statement.noninterest_income", "Noninterest revenue"),
        ("statement.net_revenue", "Total net revenue"),
    ]:
        result.append(
            dict(
                id=key,
                label=label,
                metric=deepcopy(total),
                parent=None,
                depth=0,
                kind=None,
                check=False,
                aggregation="sum",
                source_aggregation="subtotal",
            )
        )
    return result
