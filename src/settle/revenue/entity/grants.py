"""Service-period own-token compensation from grant terms, not monthly targets."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

from ..verification import digest
from .project import known


def accrued(terms, cutoff):
    if terms.get("method") != "estimated_linear_grant_date_value":
        raise ValueError("Unsupported contributor grant method")
    start = date.fromisoformat(terms["service_start"])
    duration = terms["duration_days"]
    tokens, price = Decimal(terms["tokens"]), Decimal(terms["grant_price_usd"])
    if (
        type(duration) is not int
        or duration <= 0
        or not tokens.is_finite()
        or tokens <= 0
        or not price.is_finite()
        or price <= 0
        or terms.get("quality") != "estimate"
        or not terms.get("source_refs")
    ):
        raise ValueError("Invalid contributor grant terms")
    with localcontext() as context:
        context.prec = 100

        def cumulative(day):
            # The closing balance includes service rendered on the cutoff day.
            elapsed = max(0, min((day + timedelta(days=1) - start).days, duration))
            return tokens * price * elapsed / duration

        opening = cutoff.replace(day=1) - timedelta(days=1)
        monthly = cumulative(cutoff) - cumulative(opening)
        value = monthly.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        cumulative_value = cumulative(cutoff).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    cell = known(value, quality="estimate", refs=[digest(terms), *terms["source_refs"]])
    cell["basis"] = "estimated_service_period_grant_value_not_claimed_tokens_or_market_revaluation"
    cell["reason"] = terms["uncertainty"]
    cell["grant_cumulative_value_usd"] = str(cumulative_value)
    return cell


def other_awards(terms, income_by_month, cutoff):
    """Accumulate the reviewed own-token expense lines already booked in income."""
    from ..cash_flow.model import total
    from .project import amount

    awards = {}
    for key, expense_id in (
        ("incentives", "expenses.prime_token"),
        ("listing", "expenses.liquidity"),
    ):
        flows = []
        for m in range(1, cutoff.month + 1):
            month = cutoff.strftime("%Y") + f"-{m:02}"
            rows = income_by_month.get(month, ())
            cell = next((r["metric"] for r in rows if r["id"] == expense_id), None)
            if cell is None:
                cell = known(reason="Own-token expense source unavailable")
            elif key == "listing" and month not in terms["token_listing_months"] and amount(cell):
                cell = known(reason="Listing expense lacks a reviewed own-token split")
            flows.append((month, 1, cell))
        result = total(flows, reason="Own-token award inputs incomplete")
        result.update(
            recognition="closing_balance",
            quality="estimate",
            source_paths=[*result["source_paths"], *terms["source_refs"]],
        )
        awards[key] = result
    return awards


def expenses(rows, cutoff, config):
    from copy import deepcopy

    from .build import row, subtotal
    from .project import combine

    rows = deepcopy(rows)
    cells = {r["id"]: r for r in rows}
    for key in (
        "expenses.compensation",
        "expenses.operating",
        "expenses.incentives",
        "expenses.distribution",
        "expenses.other",
    ):
        if key not in cells:
            missing = row(key, key, known(reason="Authored expense input unavailable"))
            rows.append(missing)
            cells[key] = missing
    cell = accrued(config["contributor_grant"], cutoff)
    rows.append(
        row(
            "expenses.compensation.grv",
            "Contributor GROVE compensation",
            cell,
            parent="expenses.compensation",
            depth=3,
            source_aggregation="leaf",
        )
    )
    for key in ("expenses.compensation", "expenses.operating"):
        cells[key]["metric"] = combine([cells[key]["metric"], cell])
    subtotal(
        rows,
        "expenses.total",
        "Total noninterest expense",
        [
            (key, 1)
            for key in (
                "expenses.operating",
                "expenses.incentives",
                "expenses.distribution",
                "expenses.other",
            )
        ],
    )
    return rows
