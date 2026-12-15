"""Repair missing archived Spark cash observations without replaying classified transfers."""

from copy import deepcopy

from .cash_perimeter import metrics_with_perimeter
from .classify import cash_measurements, is_cash
from .collector import balance
from .model import amount, total, validate


def _key(chain, holding, pin):
    return chain, holding["token"], holding["owner"], pin["block"], pin["before_genesis"]


def verified_balance_index(publications, configuration_revision):
    """Reuse a balance only at the identical pinned observation and perimeter."""
    keys = {}
    for publication in publications:
        document = publication["document"]
        if document["configuration_revision"] != configuration_revision:
            continue
        for chain, witness in document["balance_witnesses"].items():
            for side, pin in (witness.get("pins") or {}).items():
                for holding in witness["balances"]:
                    units = holding.get(side)
                    if units is None:
                        continue
                    key = _key(chain, holding, pin)
                    existing = keys.get(key)
                    if existing and existing[0] != units:
                        raise ValueError(f"Conflicting retained {chain} balances at the same block")
                    keys[key] = units, publication["revision_id"]
    return keys


def replay_balances(document, config, *, read=balance, cache=None, retained=None):
    if document["configuration_revision"] != config["revision"]:
        raise ValueError("Cash balance replay configuration differs")
    witnesses = document["balance_witnesses"]
    previous = cash_measurements(witnesses, config)
    if proof := document.get("cash_perimeter"):
        previous = metrics_with_perimeter(previous, document, proof)
    if any(amount(cell) != amount(document["metrics"][key]) for key, cell in previous.items()):
        raise ValueError("Retained cash metrics differ from pinned balance evidence")
    candidate = deepcopy(document)
    witnesses = candidate["balance_witnesses"]
    cache = {} if cache is None else cache
    retained = {} if retained is None else retained
    changed = False
    for chain, witness in witnesses.items():
        for row in witness["balances"]:
            token, owner = row["token"], row["owner"]
            if not is_cash(config, chain, token, owner):
                continue
            for side, pin in (witness.get("pins") or {}).items():
                if row.get(side) is not None:
                    continue
                key = _key(chain, row, pin)
                if key in retained:
                    row[side], row[side + "_source_revision"] = retained[key]
                else:
                    try:
                        if key not in cache:
                            cache[key] = read(
                                chain, token, owner, pin["block"], before_genesis=pin["before_genesis"]
                            )
                        row[side] = str(cache[key])
                    except (ValueError, KeyError):
                        continue
                row.pop(side + "_error", None)
                changed = True
    if not changed:
        return document
    metrics = candidate["metrics"]
    metrics.update(cash_measurements(witnesses, config))
    if proof:
        metrics.update(metrics_with_perimeter(metrics, candidate, proof))
    metrics["reconciliation-gap"] = total([
        ("measured-change", 1, metrics["measured-change"]),
        ("net-cash-change", -1, metrics["net-cash-change"]),
    ])
    return validate(candidate)
