"""Management margin sensitivity only. Leave accounting grant expense and equity intact."""

import calendar
import json
from decimal import ROUND_HALF_UP, Decimal, localcontext
from importlib.resources import files

from .native_contributor import terms
from .verification import digest


def market_inputs():
    root = files(__package__)
    award = json.loads(root.joinpath("contributor_compensation.json").read_text())
    grant = terms(award)
    observations = json.loads(root.joinpath("spk_daily_closes_2026.json").read_text())
    result = {}
    for month, source in observations.items():
        days = calendar.monthrange(*map(int, month.split("-")))[1]
        closes = list(map(Decimal, source["closes"]))
        if len(closes) != days or any(not v.is_finite() or v <= 0 for v in closes):
            raise ValueError("Incomplete daily SPK closes")
        with localcontext() as ctx:
            ctx.prec = 60
            units = grant["tokens"] * days * 86400 / (grant["end"] - grant["start"])
            average = sum(closes) / days
            result[month] = dict(
                daily_closes_hash=digest(source),
                archive_sha256=source["sha256"],
                url=source["url"],
                grant=digest(award),
                tokens=str(units),
                mean_close_usdt=str(average),
                amount_usd=str((units * average).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)),
            )
    return result


def margin_statement(statement, expense_input):
    """Old selections keep their own valuation policy. Only reprice complete months."""
    marks = expense_input["snapshot"]["source"].get("spk_margin_monthly_close_mean")
    if not marks:
        return statement
    rows = list(statement["lines"])
    for i, line in enumerate(rows):
        if line["id"] != "expenses.compensation.spk":
            continue
        values = line["values"].copy()
        for period in statement["periods"]:
            m = period["key"]
            if m not in marks or period["state"] != "complete":
                continue
            cell = values[m]
            if cell["status"] != "available" or not cell.get("input_revision"):
                continue
            mark = marks[m]
            if cell["input_revision"] != mark["grant"]:
                raise ValueError("SPK award differs from margin inputs")
            values[m] = {
                **cell,
                "basis": "vested_spk_at_monthly_mean_binance_utc_close",
                "value": mark["amount_usd"],
                "quality": "estimate",
                "source_refs": [*cell.get("source_refs", []), mark["daily_closes_hash"]],
            }
        rows[i] = {**line, "values": values}
    return {**statement, "lines": rows}
