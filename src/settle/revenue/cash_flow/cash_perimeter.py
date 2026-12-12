"""Measure non-ALM sUSDS and authenticated internal cash in transit."""

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, localcontext

from ..verification import digest
from .model import amount, metric, total, validate

# Ethereum custody confirmed against the cluster registry, including DevCo's
# December 2025 opening holding. ALM proxies remain allocation wallets.
SUSDS_WALLETS = (
    "0x92e4629a4510af5819d7d1601464c233599ff5ec",  # Foundation
    "0x19891541842162ad4311f14055e7221406213d67",  # DevCo
    "0x2e1b01adabb8d4981863394bea23a1263cbaedfc",  # ALM Ops multisig
    "0xdfbc82d27aa60e9f55bdfe043a881c18520b71f1",  # Foundation contractor Safe
)


def measure_susds(pins):
    from ..balance_sheet_sources import SUSDS, Reader

    reader = Reader(pins)
    holdings = {}
    for wallet in SUSDS_WALLETS:
        shares = reader.balance("ethereum", SUSDS, wallet)
        assets = (
            reader.number("ethereum", SUSDS, "convertToAssets(uint256)", shares) if shares else 0
        )
        holdings[wallet] = {"shares": str(shares), "assets": str(assets)}
    return holdings


def bridge_value(bridge, cutoff):
    from ..spark_bridge_stocks import validate as validate_bridge

    return validate_bridge(bridge, cutoff)["known_value"] if bridge is not None else None


def boundary_inputs(document, side):
    from ...domain.config import load_prime_by_id

    cutoff = date.fromisoformat(document["cutoff"])
    if side == "opening":
        cutoff = cutoff.replace(day=1) - timedelta(days=1)
    alm_chains = {chain.value for chain in load_prime_by_id("spark").alm}
    pins = {
        chain: pin
        for chain, witness in document["balance_witnesses"].items()
        if chain in alm_chains
        and (pin := (witness.get("pins") or {}).get(side))
        and not pin["before_genesis"]
    }
    return cutoff, pins


def collect(document, config, *, bridge_sources=None, cache=None):
    """Reuse exact-cutoff observations across adjacent periods in a replay."""
    from ..spark_bridge_stocks import collect as collect_bridge

    if not set(SUSDS_WALLETS) <= config["wallets"]["ethereum"].keys():
        raise ValueError("sUSDS cash wallets are outside the configured Spark cluster")
    if cache is None:
        cache = {}
    sources = bridge_sources or {}
    result = {}
    for side in ("opening", "closing"):
        cutoff, pins = boundary_inputs(document, side)
        if "ethereum" not in pins:
            result[side] = {
                "cutoff": str(cutoff),
                "ethereum_block": None,
                "holdings": None,
                "bridge": None,
            }
            continue
        key = (cutoff, tuple(sorted((ch, pin["block"]) for ch, pin in pins.items())))
        if key not in cache:
            try:
                holdings = measure_susds(pins)
            except ValueError:
                holdings = None
            bridge = (
                sources[str(cutoff)] if str(cutoff) in sources else collect_bridge(cutoff, pins)
            )
            cache[key] = {
                "cutoff": str(cutoff),
                "ethereum_block": pins["ethereum"]["block"],
                "holdings": holdings,
                "bridge": bridge,
            }
        result[side] = cache[key]
    return result


def metrics_with_perimeter(metrics, document, proof):
    updated = {}
    for side in ("opening", "closing"):
        inputs = proof[side]
        cutoff, pins = boundary_inputs(document, side)
        if str(cutoff) != inputs["cutoff"] or inputs["ethereum_block"] != pins.get(
            "ethereum", {}
        ).get("block"):
            raise ValueError("Cash perimeter cutoff differs")
        holdings, bridge = inputs["holdings"], inputs["bridge"]
        if holdings is not None and (
            "ethereum" not in pins or holdings.keys() != set(SUSDS_WALLETS)
        ):
            raise ValueError("sUSDS cash holdings differ from pinned wallet scope")
        if bridge is not None and any(
            pin["block"] != pins.get(chain, {}).get("block")
            for chain, pin in bridge["pins"].items()
            if chain != "xlayer"
        ):
            raise ValueError("Cash bridge proof uses different month-end blocks")
        if holdings is not None and any(
            not row["shares"].isdigit()
            or not row["assets"].isdigit()
            or (int(row["shares"]) == 0 and int(row["assets"]) != 0)
            for row in holdings.values()
        ):
            raise ValueError("Invalid sUSDS cash witness")
        with localcontext() as ctx:
            ctx.prec = 100
            susds = (
                sum((Decimal(row["assets"]) for row in holdings.values()), Decimal(0)) / 10**18
                if holdings is not None
                else None
            )
            if susds is not None and (not susds.is_finite() or susds < 0):
                raise ValueError("Invalid sUSDS cash value")
            transit = bridge_value(bridge, str(cutoff))
            key = side + "-cash"
            base = metrics[key]
            parts = [amount(base), susds, Decimal(transit) if transit is not None else None]
            known = (
                sum((v for v in parts if v is not None), Decimal(0))
                if any(v is not None for v in parts)
                else None
            )
        updated[key] = metric(
            known,
            complete=False,
            reason="Par wallet and vault cash plus measured non-ALM sUSDS and authenticated internal bridge claims. Other routes may be incomplete.",
            refs=[*base["source_paths"], "cash_perimeter:" + digest(inputs)],
        )
        if side == "closing":
            updated["cash-in-transit"] = metric(
                transit,
                complete=False,
                reason="Authenticated internal bridge claims already included in measured cash",
                refs=["cash_perimeter:" + digest(inputs)],
            )
    updated["measured-cash"] = updated["closing-cash"].copy()
    updated["measured-change"] = total(
        [
            ("closing-cash", 1, updated["closing-cash"]),
            ("opening-cash", -1, updated["opening-cash"]),
        ]
    )
    if "net-cash-change" in metrics:
        updated["reconciliation-gap"] = total(
            [
                ("measured-change", 1, updated["measured-change"]),
                ("net-cash-change", -1, metrics["net-cash-change"]),
            ]
        )
    return updated


def apply(document, config, proof):
    from .classify import cash_measurements

    candidate = deepcopy(document)
    candidate["cash_perimeter"] = proof
    metrics = candidate["metrics"]
    base = cash_measurements(candidate["balance_witnesses"], config)
    metrics.update(metrics_with_perimeter({**metrics, **base}, candidate, proof))
    return validate(candidate)
