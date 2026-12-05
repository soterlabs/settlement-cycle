"""Finite, reviewed launch-liquidity cash events; never classify by payer alone."""

import json
from datetime import UTC, datetime
from decimal import Decimal as D
from importlib.resources import files

from .verification import digest


def policy():
    return json.loads(files(__package__).joinpath("spark_launch_liquidity.v1.json").read_text())


def monthly(cutoff):
    source = policy()
    rows = [
        r
        for r in source["records"]
        if datetime.fromtimestamp(r["timestamp"], UTC).date().isoformat()[:7] == cutoff[:7]
        and datetime.fromtimestamp(r["timestamp"], UTC).date().isoformat() <= cutoff
    ]
    return dict(
        status="available",
        quality="estimate",
        value=str(-sum((D(r["amount_usd"]) for r in rows), D(0))),
        basis=source["basis"],
        policy_hash=digest(source),
        event_ids=[f"{r['chain']}:{r['tx_hash']}:{r['log_index']}" for r in rows],
    )
