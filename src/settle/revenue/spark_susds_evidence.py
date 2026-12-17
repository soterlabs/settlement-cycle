"""Reviewed historical sUSDS execution and bridge yield for reporting."""

import json
import re
from decimal import Decimal, localcontext
from functools import cache
from importlib.resources import files

from .verification import digest

EVIDENCE = "spark_susds_evidence.v1.json"
TRANSIT = "investment.susds.transit"
SCOPES = {"2026-04-30": "curve", "2026-06-30": "June", "2026-07-31": "July"}
HASH = re.compile(r"0x[0-9a-f]{64}")


@cache
def proof():
    data = json.loads(files(__package__).joinpath(EVIDENCE).read_text())
    cash = data["curve"]
    hashes = [r["tx"] for r in cash]
    if len(hashes) != len(set(hashes)) or any(not HASH.fullmatch(h) for h in hashes):
        raise ValueError("Duplicate or invalid Curve swap")
    for row in cash:
        shares, usd, cash_units = (
            int(row[k]) for k in ("share_units", "susds_usds_raw", "raw_usdt")
        )
        if shares * usd <= 0 or shares * cash_units >= 0:
            raise ValueError("Invalid Curve swap directions")
    seen = set()
    for claim in data["bridge"]:
        identity = claim["message"]
        opening, closing = claim["legs"]
        if (
            not HASH.fullmatch(identity)
            or identity in seen
            or any(
                not HASH.fullmatch(leg["tx"]) or leg["identity"] != identity
                for leg in claim["legs"]
            )
            or [opening["direction"], closing["direction"]] != ["sent", "arrived"]
            or opening["chain"] not in {"base", "optimism", "unichain"}
            or closing["chain"] != "ethereum"
            or int(opening["units"]) <= 0
            or opening["time"] >= closing["time"]
            or any(opening[k] != closing[k] for k in ("units", "eth_gateway", "l2_share"))
        ):
            raise ValueError("Invalid matched sUSDS withdrawal")
        seen.add(identity)
        for part in claim["values"].values():
            if not Decimal(part["amount"]).is_finite() or Decimal(part["amount"]) < 0:
                raise ValueError("Invalid sUSDS transit accrual")
    return data


def monthly(cutoff):
    scope = SCOPES.get(cutoff)
    if scope is None:
        from .spark_conversions import monthly as conversion

        return conversion(cutoff, "sUSDS")
    data = proof()
    with localcontext() as ctx:
        ctx.prec = 100
        if scope == "curve":
            rows = data["curve"]
            value = (
                Decimal(sum(int(r["susds_usds_raw"]) + int(r["raw_usdt"]) * 10**12 for r in rows))
                / 10**18
            )
            basis = "actual_curve_swap_proceeds_less_pinned_sUSDS_value_excluding_lp_flows"
        else:
            rows = [r for r in data["bridge"] if scope in r["values"]]
            value = sum((Decimal(r["values"][scope]["amount"]) for r in rows), Decimal(0))
            basis = "authenticated_bridge_custody_share_value_growth_at_exact_timestamps"
    return dict(
        status="available",
        quality="supported",
        value=str(value),
        basis=basis,
        source_paths=[EVIDENCE, digest(rows)],
        event_count=len(rows),
    )
