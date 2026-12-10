"""Contractual income apportionment is distinct from economic asset ownership.

D-276 retains JAAA's original MSC daily-wallet allocation rule. A later
normalizer includes pending claims for asset/debt valuation; feeding that larger
denominator into this contract rule would restate Sky's agreed income share.
No posted venue-profit amount is used as a fallback for observed revenue.
"""

from datetime import date
from decimal import Decimal

import pandas as pd


def daily_basis(config, venue, entry, values):
    rule = config.get("sde_income_allocation_basis", {}).get(venue.id)
    if rule is None:
        return values, None
    if (
        config["prime"] != "grove"
        or venue.id != "E8"
        or entry.kind != "capped"
        or rule != "original_msc_daily_wallet_D276"
    ):
        raise ValueError("Unreviewed reporting Sky-income allocation basis")
    rows = []
    for row in values.to_dict("records"):
        day = row["block_date"]
        if not isinstance(day, date):
            raise ValueError("Sky-income wallet basis requires dated daily observations")
        wallet = Decimal(str(row["wallet_value"]))
        pending = Decimal(str(row["pending_value"]))
        gross = Decimal(str(row["uncapped_value"]))
        if (
            any(not x.is_finite() or x < 0 for x in (wallet, pending, gross))
            or wallet + pending != gross
        ):
            raise ValueError("Daily owned values do not reconcile for contractual allocation")
        rows.append(
            dict(
                **{k: v for k, v in row.items() if k not in {"cum_value", "uncapped_value"}},
                cum_value=min(wallet, entry.cap_usd) if entry.is_active_on(day) else Decimal(0),
                uncapped_value=wallet,
            )
        )
    return pd.DataFrame(rows), rule
