"""D-145 reviewed 2026 customer incentives. The recipient purpose is provisional."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from importlib.resources import files


def records():
    path = files(__package__).joinpath("spark_stablecoin_incentives.v1.json")
    return json.loads(path.read_text())["records"]


def apply(snapshot):
    """Integrate the dated disjoint leaf into each populated expense subtotal."""
    rows = {r["id"]: r["values"] for r in snapshot["lines"]}
    months = set()
    for event in records():
        month = datetime.fromtimestamp(event["timestamp"], UTC).strftime("%Y-%m")
        months.add(month)
        cost = -Decimal(event["amount_usd"])
        for key in ("expenses.stablecoin", "expenses.incentives", "expenses.total"):
            if rows[key].get(month) is None:
                raise ValueError("Reviewed incentive month has no base expense input")
            rows[key][month] = str(Decimal(rows[key][month]) + cost)
    snapshot["id"] = "spark-expenses-2026.v3"
    snapshot["source"]["stablecoin_incentives"] = {
        "input": "spark_stablecoin_incentives.v1.json",
        "reference": "accounting-reference:D-145",
        "methodology": "Provisionally classified as OKX customer incentive funding",
        "months": sorted(months),
    }
    return snapshot
