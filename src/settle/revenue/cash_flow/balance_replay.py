"""Repair missing archived Spark cash observations without replaying classified transfers."""

from copy import deepcopy

from .classify import cash_measurements, is_cash
from .collector import balance
from .model import amount, total, validate


def replay_arbitrum(document, config, *, read=balance, cache=None):
    if document["configuration_revision"] != config["revision"]:
        raise ValueError("Cash balance replay configuration differs")
    witnesses = document["balance_witnesses"]
    chain = witnesses.get("arbitrum", {})
    if not chain.get("pins") or not chain.get("balances"):
        return document
    previous = cash_measurements(witnesses, config)
    if any(amount(cell) != amount(document["metrics"][key]) for key, cell in previous.items()):
        raise ValueError("Retained cash metrics differ from pinned balance evidence")
    candidate = deepcopy(document)
    witnesses = candidate["balance_witnesses"]
    chain = witnesses["arbitrum"]
    cache = {} if cache is None else cache
    changed = False
    for row in chain["balances"]:
        token, owner = row["token"], row["owner"]
        if not is_cash(config, "arbitrum", token, owner):
            continue
        for side, pin in chain["pins"].items():
            if row.get(side) is not None:
                continue
            key = token, owner, pin["block"], pin["before_genesis"]
            try:
                if key not in cache:
                    cache[key] = read("arbitrum", token, owner, pin["block"], before_genesis=pin["before_genesis"])
                row[side] = str(cache[key])
            except (ValueError, KeyError):
                continue
            row.pop(side + "_error", None)
            changed = True
    if not changed:
        return document
    metrics = candidate["metrics"]
    metrics.update(cash_measurements(witnesses, config))
    metrics["reconciliation-gap"] = total([
        ("measured-change", 1, metrics["measured-change"]),
        ("net-cash-change", -1, metrics["net-cash-change"]),
    ])
    return validate(candidate)
