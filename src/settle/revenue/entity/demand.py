"""Demand-only reporting: preserve published entitlements and exclude allocation placeholders."""

from copy import deepcopy

from .project import combine, inactive, known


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
    definitions = [
        ("demand.agent_rate", "Agent rate (AR)"),
        ("demand.distribution_rewards", "Distribution rewards (DR)"),
    ]
    if config["prime"] == "skybase":
        definitions.append(("demand.gar", "Governance accessibility rewards (GAR)"))
    if monthly and not gar_active:
        gar = monthly["metrics"].get("demand.gar", {})
        if gar.get("value") not in (None, "0", "0.00"):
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
            if cell.get("value") not in (None, "0", "0.00"):
                raise ValueError("Published DR conflicts with its retired eligibility")
            cell = inactive(
                "Distribution rewards ended; treasury agent-rate runoff remains separate"
            )
        if key == "demand.gar" and not gar_active:
            cell = inactive("GAR ended before this service month under config/skybase.yaml")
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
