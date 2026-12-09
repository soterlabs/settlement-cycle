"""Approved entitlements and dated corrections parsed from original posts."""

import calendar
import re
from decimal import Decimal

from .official_sources import own_demand, tables
from .project import known


def corrected_demand(prime):
    """Place both posted reconciliation deltas in their original earning months."""
    from ..verification import digest

    if prime not in {"keel", "obex"}:
        raise ValueError("Demand corrections require an explicit prime policy")
    corrections = {}
    for topic, predicate in [
        (
            28037,
            lambda t: (
                t["prime"] == prime
                and t["rows"]
                and t["rows"][0][1:3] == ["AR", "DR"]
                and t["rows"][0][-1] == "Δ"
            ),
        ),
        (28150, lambda t: t["heading"] == prime.capitalize()),
    ]:
        rows, ref = source_tables(topic, predicate)
        column = rows[0].index("Δ DV") if "Δ DV" in rows[0] else len(rows[0]) - 1
        for r in rows[1:]:
            found = re.search(r"2026-\d\d", r[0]) if r else None
            if found:
                corrections.setdefault(found[0], []).append(
                    dict(
                        value=str(number(r[column])),
                        source_hash=ref,
                        source_topic=topic,
                    )
                )
    result = {}
    for m in range(1, 13):
        month = f"2026-{m:02}"
        official = own_demand(prime, month)
        if official:
            parts = [official, *corrections.get(month, [])]
            result[month] = {
                **official,
                "value": str(sum((number(r["value"]) for r in parts), Decimal(0))),
                "source_hash": digest(parts),
                "components": parts,
            }
    return result


def number(value):
    value = value.replace(",", "").replace("\N{MINUS SIGN}", "-").replace("USDS", "").strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
        raise ValueError("Invalid posted amount")
    return Decimal(value)


def source_tables(topic, predicate):
    all_tables, ref = tables(topic)
    selected = [t for t in all_tables if predicate(t)]
    if len(selected) != 1:
        raise ValueError("Official demand table is not unique")
    return selected[0]["rows"], ref


def skybase(monthly, historical_gar):
    r1, ref1 = source_tables(
        28037, lambda t: t["prime"] == "skybase" and "Demand-side" in t["heading"]
    )
    columns = r1[0]
    corrected = {}
    for r in r1[1:]:
        found = re.search(r"2026-\d\d", r[0]) if r else None
        if found:
            corrected[found[0]] = {k: number(r[columns.index(k)]) for k in ("AR", "DR")}
    r3, ref3 = source_tables(28273, lambda t: t["heading"] == "Monthly additions")
    additions = {r[0]: number(r[-1]) for r in r3[1:] if r and re.fullmatch(r"2026-\d\d", r[0])}
    r2, ref2 = source_tables(
        28150, lambda t: any(r and "June agent-rate correction" in r[0] for r in t["rows"])
    )
    june = [r for r in r2 if r and "June agent-rate correction" in r[0]]
    if len(june) != 1:
        raise ValueError("June agent-rate correction missing")
    june_delta = number(june[0][-1])
    result = {}
    for m in range(1, 13):
        month = f"2026-{m:02}"
        cutoff = month + f"-{calendar.monthrange(2026, m)[1]:02}"
        official = own_demand("skybase", month)
        saved = monthly.get(month, {})
        metrics = saved.get("metrics", {})
        refs = [ref1, ref2, ref3]
        if month == "2026-01":
            # Skybase's first posted own-month settlement is February.
            # January's earnings are the separately dated DR and GAR catch-ups.
            ar = dr = Decimal(0)
        elif month in corrected:
            ar, dr = corrected[month]["AR"], corrected[month]["DR"]
        elif official and metrics:
            ar = number(metrics["demand.agent_rate"]["value"])
            gar = number(metrics.get("demand.gar", {}).get("value") or "0")
            total = number(official["value"]) + (june_delta if month == "2026-06" else 0)
            dr = total - ar - gar
            refs.append(official["source_hash"])
        else:
            continue
        gar = (
            number(historical_gar[month]["value"])
            if month in historical_gar
            else number(metrics.get("demand.gar", {}).get("value") or "0")
        )
        dr += additions.get(month, Decimal(0))
        values = {
            k: known(v, refs=refs)
            for k, v in [
                ("demand.agent_rate", ar),
                ("demand.distribution_rewards", dr),
                ("demand.gar", gar),
                ("demand.total", ar + dr + gar),
            ]
        }
        result[month] = dict(cutoff=cutoff, metrics=values)
    return result
