"""Spark ALM execution results at reporting par, excluding LP and issuer income."""

import json
from decimal import Decimal
from functools import cache
from importlib.resources import files

from .verification import digest

FILE = "spark_conversions.v1.json"
METRIC = "investment.venue.pyusd_conversion"


@cache
def proof():
    return json.loads(files(__package__).joinpath(FILE).read_text())


def monthly(cutoff, asset="PYUSD"):
    rows = proof()["trades"].get(cutoff, {}).get(asset)
    if not rows:
        return None
    net = sum(int(r["asset_wei"]) + int(r["cash_wei"]) for r in rows.values())
    return dict(
        kind="execution",
        status="available",
        quality="supported",
        value=str(Decimal(net).scaleb(-18)),
        basis=f"{asset} execution result at par, sUSDS shares converted at trade block",
        source_paths=[FILE, digest(rows)],
        event_count=sum(r["count"] for r in rows.values()),
    )
