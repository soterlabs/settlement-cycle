"""Reviewed onchain capital receipts; never infer opening equity from a residual."""

import json
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from importlib.resources import files

from ..cash_flow.collector import TRANSFER
from ..verification import digest
from .project import known


def calculate(config, cutoff, source, payments):
    if (
        source.get("schema_version") != "entity-capital-receipts.v1"
        or source.get("prime") != config["prime"]
    ):
        raise ValueError("Capital receipt source scope differs")
    if source.get("chain") != "ethereum" or source.get("chain_id") != 1:
        raise ValueError("Capital proof must be Ethereum mainnet")
    if source.get("opening_capital_complete") is not False:
        raise ValueError("Opening capital must be independently sourced")
    records = payments["records"]
    classified = {
        (r["Tx hash"].lower(), int(r["Log index"]))
        for r in records
        if r.get("reporting_classification") in ("contributed_capital", "external_capital")
    }
    selected, amounts, seen = [], [], set()
    estimated = False
    for proof in source["receipts"]:
        log, block = proof["log"], proof["block"]
        identity = (proof["transactionHash"].lower(), int(log["logIndex"], 16))
        if identity in seen:
            raise ValueError("Duplicate capital receipt")
        seen.add(identity)
        chain = "ethereum"
        topics = log["topics"]
        token = config["tokens"].get(chain, {}).get(log["address"].lower(), {})
        if (
            int(proof["status"], 16) != 1
            or log.get("removed", False) is not False
            or log["transactionHash"].lower() != identity[0]
            or log["blockHash"].lower() != block["hash"].lower()
            or int(log["blockNumber"], 16) != int(block["number"], 16)
            or len(topics) != 3
            or topics[0].lower() != TRANSFER
            or token.get("symbol") not in ("USDS", "USDC", "USDT", "DAI")
            or not token.get("cash")
        ):
            raise ValueError("Capital transfer receipt differs")
        receiver = "0x" + topics[2][-40:].lower()
        if receiver not in config["wallets"][chain]:
            raise ValueError("Capital receiver is outside controlled perimeter")
        if "0x" + topics[1][-40:].lower() in config["wallets"][chain]:
            raise ValueError("Internal transfers cannot contribute capital")
        day = datetime.fromtimestamp(int(block["timestamp"], 16), UTC).date()
        with localcontext() as ctx:
            ctx.prec = 100
            value = Decimal(int(log["data"], 16)) / 10 ** token["decimals"]
        matches = [
            r
            for r in records
            if r["Tx hash"].lower() == identity[0]
            and r["Log index"]
            and int(r["Log index"]) == identity[1]
        ]
        if len(matches) != 1:
            raise ValueError("Capital receipt lacks unique reviewed classification")
        record = matches[0]
        if (
            record.get("reporting_classification")
            not in ("contributed_capital", "external_capital")
            or record["Receiving wallet"].lower() != receiver
            or (
                log["address"].lower() != record["Token"].lower()
                if record.get("Token")
                else token["symbol"] != "USDS"
            )
            or Decimal(record.get("Amount") or record["USDS"]) != value
            or value <= 0
            or record["Cast date"] != str(day)
        ):
            raise ValueError("Capital receipt amount/date/classification differs")
        if day <= cutoff:
            selected.append(proof)
            amounts.append(value)
            estimated = estimated or record.get("quality") == "estimate"
    if seen != classified:
        raise ValueError("Every capital classification requires retained receipt proof")
    initial_policy = config.get("capital_measurement", {})
    complete = (
        config["prime"] == "keel"
        and initial_policy.get("method")
        == "confirmed_genesis_cash_with_prelaunch_net_assets_in_retained_earnings"
        and config.get("opening_measurement", {}).get("method")
        == "prelaunch_cash_less_measured_debt"
        and config.get("operating_costs_scope") == "sky-funded-excluded"
    )
    with localcontext() as ctx:
        ctx.prec = 100
        amount = sum(amounts, Decimal(0)) if amounts or complete else None
    result = known(
        amount,
        complete=complete,
        recognition="closing_balance",
        reason="Verified cash contributions only; opening capital and non-cash genesis deductions remain unresolved",
        refs=[digest(source), digest(initial_policy)] if complete else [digest(source)],
        quality="estimate" if estimated else "supported",
    )
    if complete:
        result["basis"] = (
            "confirmed_genesis_cash_initial_net_assets_separately_measured_in_retained_equity"
        )
    result["capital_receipt_proofs"] = selected
    return result


def collect(config, cutoff):
    path = config.get("capital_receipts")
    if not path:
        return None
    source = json.loads(files(__package__).joinpath(path).read_text())
    payments = json.loads(
        files(__package__).joinpath(config["prime"] + "-payments.json").read_text()
    )
    return calculate(config, cutoff, source, payments)
