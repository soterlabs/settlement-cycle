"""Grove's posted demand entitlements, with Chronicle backlog earned by month."""

import calendar
import re
from copy import deepcopy
from decimal import Decimal

from .official_sources import own_demand
from .posted_demand import number, source_tables
from .project import combine, known, signed


def sources():
    rows, ref = source_tables(
        28037,
        lambda t: t["prime"] == "grove" and t["rows"] and t["rows"][0][1:4] == ["AR", "DR", "CP"],
    )
    column = rows[0].index("Open-source Sum")
    settled_column = rows[0].index("Forum Sum")
    correction_column = rows[0].index("Δ")
    result = {}
    for r in rows[1:]:
        match = re.search(r"2026-\d\d", r[0]) if r else None
        if match:
            # The executed correction is the posted delta on top of the
            # original entitlement. A rounded diagnostic source sum may differ
            # by one dollar; it is not the binding settlement instruction.
            corrected = number(r[settled_column]) + number(r[correction_column])
            if abs(corrected - number(r[column])) > Decimal("1"):
                raise ValueError("Grove posted demand correction control differs")
            result[match[0]] = dict(value=str(corrected), source_hash=ref)
    for m in range(6, 13):
        month = f"2026-{m:02}"
        posted = own_demand("grove", month)
        if posted:
            result[month] = posted
    return result


def apply(rows, native, cutoff, config):
    month = str(cutoff)[:7]
    posted = config.get("posted_demand", {}).get(month)
    if not posted or cutoff.day != calendar.monthrange(cutoff.year, cutoff.month)[1]:
        return rows
    rows = deepcopy(rows)
    cells = {r["id"]: r for r in rows}
    indexed = config.get("monthly_income", {}).get(month, {}).get("metrics", {})
    ar = deepcopy(
        indexed.get("demand.agent_rate")
        or cells.get("demand.agent_rate", {}).get("metric")
        or known(reason="Treasury agent rate missing")
    )
    # Published summary metrics predate entity quality metadata. They remain
    # supported source amounts; normalize at this projection boundary.
    ar.setdefault("quality", "supported")
    fact = native.get("chronicle") or {}
    if (
        fact.get("evidence")
        and fact["evidence"]["original_settlement_source_hash"] != config["chronicle_source_hash"]
    ):
        raise ValueError("Chronicle earning inputs differ from configured source")

    def cp(period):
        value = fact.get("monthly", {}).get(period)
        return known(
            value,
            quality="estimate",
            refs=[fact["evidence_hash"]] if value is not None else [],
            reason="Chronicle earning-period reconstruction unavailable",
        )

    terms = [known(posted["value"], refs=[posted["source_hash"]])]
    if month <= "2026-03":
        terms.append(cp(month))
    elif month == "2026-04":
        terms.extend(
            [
                known(
                    -Decimal(str(config["chronicle_paid"][month])),
                    refs=[config["chronicle_source_hash"]],
                ),
                cp(month),
            ]
        )
    elif month == "2026-05":
        terms.append(signed(cp("2026-04"), -1))
    total = combine(terms)
    dr = combine([total, signed(ar, -1)])
    dr["quality"] = "estimate"  # Published total less the independently sourced agent rate.
    old_total = deepcopy(
        (cells.get("statement.demand") or cells.get("demand.total") or {}).get("metric")
        or known(reason="Original demand subtotal missing")
    )
    for key, cell in [
        ("demand.agent_rate", ar),
        ("demand.distribution_rewards", dr),
        ("demand.total", total),
        ("statement.demand", total),
    ]:
        if key in cells:
            cells[key]["metric"] = deepcopy(cell)
            cells[key].pop("components", None)
    if "statement.noninterest_income" in cells:
        cells["statement.noninterest_income"]["metric"] = combine(
            [
                cells["statement.noninterest_income"]["metric"],
                signed(old_total, -1),
                total,
            ]
        )
        cells["statement.noninterest_income"].pop("components", None)
    # Chronicle is included in DR, not another demand component beside it.
    return [r for r in rows if r["id"] != "demand.chronicle_points"]
