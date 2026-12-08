"""Osero's allocator income: yield only, separately from treasury and services cash."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext

from ..verification import digest
from .demand import rows as demand_rows
from .project import combine, inactive, known, signed


def rows(base, cutoff, config, sources):
    from .build import row

    month = str(cutoff)[:7]
    result = demand_rows(base, cutoff, config)[:2]
    eligibility = date.fromisoformat(config["lifecycle"]["agent_rate_from"])
    if cutoff < eligibility:
        for r in result:
            r["metric"] = inactive("Before Osero agent-rate/allocation eligibility")
    raw = sources.get(month)
    if raw and (
        raw["prime_id"] != "osero"
        or raw["period"].get("start") != month + "-01"
        or raw["period"].get("end") != str(cutoff)
    ):
        raise ValueError("Osero income source period differs")

    def subtotal(key, label, terms):
        cells = {r["id"]: r["metric"] for r in result}
        eligible = [
            (k, sign) for k, sign in terms if cells[k].get("applicability") != "not_applicable"
        ]
        cell = (
            combine([signed(cells[k], sign) for k, sign in eligible])
            if eligible
            else inactive("No applicable activity")
        )
        spec = row(key, label, cell, source_aggregation="subtotal")
        if eligible:
            spec["components"] = [dict(id=k, sign=sign) for k, sign in eligible]
        result.append(spec)

    subtotal("statement.demand", "Demand-side revenue", [(r["id"], 1) for r in result])
    # Contract period detail is absent; the provided actual receipt-month schedule
    # is provisional revenue, never another expense or intercompany grant.
    service = config.get("services_income")
    value = service["values"].get(month) if service and str(cutoff) <= service["through"] else None
    if cutoff.day != __import__("calendar").monthrange(cutoff.year, cutoff.month)[1]:
        value = None
    if service:
        result.append(
            row(
                "revenue.services",
                "Services revenue",
                known(
                    value,
                    recognition="receipt",
                    quality="estimate",
                    refs=[digest(service)],
                    reason="Only reviewed full-month contract receipts supplied",
                ),
            )
        )
    subtotal(
        "statement.noninterest_income",
        "Noninterest revenue",
        [("statement.demand", 1)] + ([("revenue.services", 1)] if service else []),
    )
    native = []
    rewards = []
    for spec in config["income_venues"]:
        key = "investment." + spec["key"]
        first = date.fromisoformat(spec["first_activity"]["date"])
        cell = (
            inactive("Before first allocation")
            if cutoff < first
            else known(reason="Retained native yield source unavailable")
        )
        reward = deepcopy(cell)
        if cutoff >= first and raw:
            matches = [
                r
                for group in ("venue_breakdown", "reporting_only_breakdown")
                for r in raw.get(group, [])
                if r.get("venue_id") == spec["venue"]
            ]
            views = [
                r
                for r in raw.get("venue_views", {}).get("reporting", [])
                if r.get("venue_id") == spec["venue"]
            ]
            if len(matches) == 1 and (
                not views
                or (
                    len(views) == 1
                    and views[0].get("enabled")
                    and views[0].get("status") == "available"
                )
            ):
                observed = matches[0]
                try:
                    revenue, external, share = [
                        Decimal(observed[k]) for k in ("revenue", "external_revenue", "sd_share")
                    ]
                    if (
                        not all(x.is_finite() for x in (revenue, external, share))
                        or share != 0
                        or observed["pricing_category"] != spec["category"]
                    ):
                        raise ValueError("Unsupported ownership/category")
                    with localcontext() as ctx:
                        ctx.prec = 100
                        cell = known(revenue - external, refs=[raw["_revision_id"]])
                        cell["basis"] = "retained_capital_adjusted_native_yield_after_embedded_fees"
                        reward = known(external, recognition="receipt", refs=[raw["_revision_id"]])
                except (KeyError, ValueError, ArithmeticError):
                    pass
        result.append(row(key, spec["label"], cell, family=spec["family"]))
        native.append((key, 1))
        reward_key = "rewards.allocations." + spec["venue"]
        result.append(
            row(reward_key, spec["label"] + " rewards", reward, family="Allocation-linked rewards")
        )
        rewards.append((reward_key, 1))
    subtotal("statement.investment_income", "Allocation revenue", native + rewards)
    # Funding is a financing cost, never debt principal or closing debt.
    monthly = config.get("monthly_income", {}).get(month)
    if monthly and monthly["cutoff"] > str(cutoff):
        monthly = None
    funding = deepcopy(
        (monthly or {}).get("metrics", {}).get("funding.sky.net")
        or next(
            (r["values"][month] for r in base["lines"] if r["id"] == "funding.sky.net"), known()
        )
    )
    funding.setdefault("quality", "supported")
    if cutoff < date.fromisoformat(config["income_venues"][0]["first_activity"]["date"]):
        funding = inactive("Before first allocator draw")
    result.append(row("funding.sky.net", "Sky funding interest", funding))
    subtotal(
        "statement.net_interest_income",
        "Net interest income",
        [("statement.investment_income", 1), ("funding.sky.net", -1)],
    )
    subtotal(
        "statement.net_revenue",
        "Total net revenue",
        [("statement.noninterest_income", 1), ("statement.net_interest_income", 1)],
    )
    return result


def services_source(source, config):
    """Authenticate the approved receipt-month schedule before adding revenue."""
    from datetime import UTC, datetime

    from ..cash_flow.collector import TRANSFER

    if (
        source.get("schema_version") != "entity-services-receipts.v1"
        or source.get("prime") != config["prime"]
        or source.get("year") != 2026
        or config["prime"] != "osero"
    ):
        raise ValueError("Services income source scope differs")
    through = date.fromisoformat(source["through"])
    if through.year != 2026 or through >= datetime.now(UTC).date():
        raise ValueError("Services source must cover completed 2026 dates")
    totals = {f"2026-{m:02}": Decimal(0) for m in range(1, 13)}
    if set(source["values"]) != set(totals):
        raise ValueError("Services source calendar differs")
    seen = set()
    for e in source["events"]:
        day = datetime.fromtimestamp(e["timestamp"], UTC).date()
        identity = (e["tx_hash"], e["log_index"])
        if (
            identity in seen
            or day.year != 2026
            or day > through
            or e["chain"] != "ethereum"
            or e["topic0"] != TRANSFER
            or "0x" + e["topic1"][-40:] != config["services_payer"]
            or "0x" + e["topic2"][-40:] != config["services_receiver"]
            or e["address"] != "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
        ):
            raise ValueError("Services receipt identity differs")
        seen.add(identity)
        value = Decimal(int(e["data"], 16)) / 10**18
        if value < 1000:
            raise ValueError("Services test transfer is not revenue")
        totals[str(day)[:7]] += value
    import calendar

    for month, value in source["values"].items():
        end = date.fromisoformat(month + "-01").replace(
            day=calendar.monthrange(2026, int(month[-2:]))[1]
        )
        if end > through:
            if value is not None:
                raise ValueError("Services source certifies an uncovered month")
        elif value is None or Decimal(value) != totals[month]:
            raise ValueError("Services monthly receipt control differs")
    return source
