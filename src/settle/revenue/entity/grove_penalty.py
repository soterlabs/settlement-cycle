"""Earned-period launch penalties from original settlement instructions.

The monthly split of the retrospective penalty is an estimate based on each
month's published correction. It is not a new tax on reconstructed revenue.
The genesis deduction is a noncash settlement of pre-existing expense: do not
expense the deduction again in April or classify it as a cash payment.
"""

import calendar
import re
from copy import deepcopy
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from ..verification import canonical, digest
from .official_sources import load, text
from .posted_demand import number, source_tables
from .project import combine, known


def chapter(topic, month):
    source = load(topic)
    body = text(next(p["cooked"] for p in source["posts"] if p["post_number"] == 1))
    match = re.search(
        rf"Grove Settlement for {month} 2026(.*?)(?=Grove Settlement (?:Mint|Send))",
        body,
        re.I,
    )
    if not match:
        raise ValueError("Grove penalty instruction chapter missing")
    return match[1], source["content_sha256"]


def unique_amount(body, pattern):
    values = re.findall(pattern, body, re.I)
    if len(values) != 1:
        raise ValueError("Grove penalty amount is not unique")
    return number(values[0])


def split(total, weights):
    """Signed earning corrections can produce a credit in a loss-making month."""
    with localcontext() as context:
        context.prec = 100
        denominator = sum(weights.values(), Decimal(0))
        if total < 0 or denominator <= 0 or not weights:
            raise ValueError("Invalid launch penalty allocation")
        result = {
            m: (total * v / denominator).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            for m, v in weights.items()
        }
        result[max(result)] += total - sum(result.values(), Decimal(0))
        return result


def sources():
    sv, sv_ref = source_tables(
        28037, lambda t: t["prime"] == "grove" and "Supply-side (SV)" in t["heading"]
    )
    dv, dv_ref = source_tables(
        28037,
        lambda t: t["prime"] == "grove" and t["rows"] and t["rows"][0][1:4] == ["AR", "DR", "CP"],
    )

    def months(rows):
        return {match[0]: r for r in rows[1:] if (match := re.search(r"2026-\d\d", r[0]))}

    supply, demand = months(sv), months(dv)
    if set(supply) != set(demand) or set(supply) != {f"2026-{m:02}" for m in range(1, 6)}:
        raise ValueError("Grove retrospective penalty window differs")
    june, june_ref = chapter(28038, "June")
    retrospective = unique_amount(june, r"Penalty\s*:\s*-\s*([\d,]+(?:\.\d+)?)\s*USDS")
    weights = {m: number(supply[m][-1]) + number(demand[m][-1]) for m in supply}
    values = split(retrospective, weights)
    march, march_ref = chapter(27844, "March")
    gross = unique_amount(march, r"Sub Total\s*:\s*([\d,]+(?:\.\d+)?)\s*USDS")
    net = unique_amount(march, r"Demand-side Total with .*?Penalty\s*:\s*([\d,]+(?:\.\d+)?)\s*USDS")
    if gross < net:
        raise ValueError("Grove March penalty has an invalid sign")
    values["2026-03"] += gross - net
    may, may_ref = chapter(27962, "May")
    values["2026-05"] += unique_amount(may, r"Penalty\s*:\s*-\s*([\d,]+(?:\.\d+)?)\s*USDS")
    july, july_ref = chapter(28151, "July")
    values["2026-06"] = -unique_amount(
        july, r"June token-launch-penalty base credit\s*:\s*([\d,]+(?:\.\d+)?)\s*USDS"
    )
    # The genesis deduction covers income earned before March, including 2025.
    # In 2026 January/February the original settled supply share was zero;
    # Spark's accord pass-through was earned in 2025, not its 2026 payment month.
    genesis = load(27828)
    genesis_body = text(next(p["cooked"] for p in genesis["posts"] if p["post_number"] == 1))
    if "30% fee on Grove" not in genesis_body:
        raise ValueError("Original genesis launch-penalty rule differs")
    refs = [sv_ref, dv_ref, june_ref, march_ref, may_ref, july_ref, genesis["content_sha256"]]
    # D-025. Prior settlements (Jul-Sep) plus Spark share earned Jul-Oct,
    # including October's delayed payment. These are opening inputs in USDS.
    opening = [4186, 26469, 104924, "351636.67", "680229.33", 625069, 78394]
    withheld = unique_amount(genesis_body, r"Less Token Launch Penalty:\s*([\d,]+) USDS")
    remainder = withheld - sum(map(Decimal, opening)) * Decimal(".30")
    for month in ("2026-01", "2026-02"):
        if number(supply[month][sv[0].index("Settled (Forum)")]) != 0:
            raise ValueError("Early Grove penalty needs a reviewed supply entitlement")
        charge = number(demand[month][dv[0].index("Forum Sum")]) * Decimal(".30")
        values[month] += charge
        remainder -= charge
    if abs(remainder) > Decimal(".50"):
        raise ValueError("Genesis deduction no longer reconciles to nearest USDS")
    values["2026-02"] += remainder
    return dict(
        months={m: str(v) for m, v in values.items()},
        source_refs=refs,
        input_hash=digest(
            canonical(
                dict(opening=opening, weights=weights, retrospective=retrospective, refs=refs)
            )
        ),
        basis="published_penalties_by_earning_month_signed_trueup_split_estimated",
        limitation="Jan-May split of the retrospective charge is estimated",
    )


def expenses(rows, cutoff, config):
    from .build import row, subtotal

    rows = deepcopy(rows)
    indexed = {r["id"]: r for r in rows}
    for key in (
        "expenses.operating",
        "expenses.incentives",
        "expenses.distribution",
        "expenses.other",
    ):
        if key not in indexed:
            missing = row(key, key, known(reason="Authored expense input unavailable"))
            rows.append(missing)
            indexed[key] = missing
    source = config["launch_penalties"]
    cell = penalty_cell(source, cutoff)
    rows.append(
        row(
            "expenses.launch_penalty",
            "Token launch penalty",
            cell,
            parent="expenses.other",
            depth=2,
            source_aggregation="leaf",
        )
    )
    indexed["expenses.other"]["metric"] = combine([indexed["expenses.other"]["metric"], cell])
    subtotal(
        rows,
        "expenses.total",
        "Total noninterest expense",
        [
            (k, 1)
            for k in (
                "expenses.operating",
                "expenses.incentives",
                "expenses.distribution",
                "expenses.other",
            )
        ],
    )
    return rows


def penalty_cell(source, cutoff):
    complete_month = cutoff.day == calendar.monthrange(cutoff.year, cutoff.month)[1]
    cell = known(
        source["months"].get(str(cutoff)[:7], "0") if complete_month else None,
        quality="estimate" if cutoff < date(2026, 6, 1) else "supported",
        refs=[source["input_hash"], *source["source_refs"]],
        reason="Penalty earning schedule only supplied for complete months",
    )
    cell["basis"] = source["basis"]
    return cell
