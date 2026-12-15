"""Closing-only configured positions; never replay settlement or infer principal from income."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from ...domain.config import load_prime_by_id
from ...normalize.positions import get_position_value
from ..spark_onchain import certified_boundary
from .project import known


def collect(config, cutoff, raw, evidence, progress=None):
    prime = load_prime_by_id(config["prime"])
    observed = {
        r["venue_id"]: r
        for r in (raw or {}).get("venue_views", {}).get("reporting", [])
        if r.get("enabled")
    }
    excluded = set(config["cash_venue_ids"]) | set(config["noncash_venues"])
    # Typed reporting extensions (see config.reporting_prime) report their own
    # positions; a canonical reporting-only venue they replace has no stock here.
    excluded |= {spec["id"] for spec in config.get("extra_reporting_venues", [])}
    candidates = [
        v
        for v in prime.venues
        if v.reporting_view.enabled
        and (v.start_date is None or v.start_date <= cutoff)
        and v.id not in excluded
        and (v.id not in observed or observed[v.id].get("position_value_usd") is None)
    ]
    pins = {
        ch: s.get("pins", {}).get("closing", {}).get("block")
        for ch, s in evidence["chains"].items()
    }
    result = {}

    def value(v):
        ch = str(v.chain)
        try:
            block = pins.get(ch)
            if block is None:
                block = certified_boundary(ch, cutoff, 64)
            # NFT collection requires its separate historical inventory. Do not
            # start an unbounded genesis log scan from a closing-stock job.
            if v.lp_kind == "uniswap_v3":
                raise ValueError("Historical NFT inventory required")
            amount = get_position_value(prime, v, block)
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
                raise ValueError("Invalid closing value")
            cell = known(amount, recognition="closing_balance", refs=[f"{ch}:{block}:{v.id}"])
            cell["closing_evidence"] = {
                "chain": ch,
                "block": block,
                "venue": v.id,
                "method": "configured_get_position_value",
            }
        except Exception as exc:
            cell = known(
                reason="Closing position collection unavailable: " + type(exc).__name__,
                recognition="closing_balance",
            )
        if progress:
            progress(ch, "closing:" + v.id + ":" + cell["status"])
        return v.id, cell

    with ThreadPoolExecutor(max_workers=3) as pool:
        result.update(pool.map(value, candidates))
    return result
