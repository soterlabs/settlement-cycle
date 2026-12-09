"""Pinned underlying value of yield-bearing cash equivalents; pure builder inputs."""

from decimal import Decimal, localcontext

from ...domain.primes import Address, Chain
from ...extract import rpc
from ..verification import digest


def enrich(evidence, config):
    """Keep raw captures immutable; retain public getter results in the bundle."""
    with localcontext() as ctx:
        ctx.prec = 100
        result = dict(
            schema_version="cash-equivalent-values.v1", balances={}, events={}, getters=[]
        )
        memo = {}
        assets_at = {}

        def value(chain, token, units, block, meta):
            if not units:
                return "0"
            key = chain, token, units, block
            if key not in memo:
                asset_key = chain, token, block
                if asset_key not in assets_at:
                    raw_asset = rpc.eth_call(
                        Chain(chain), Address.from_str(token), "0x38d52e0f", block
                    )
                    if len(raw_asset) != 66 or int(raw_asset[2:26], 16) != 0:
                        raise ValueError("Invalid cash-equivalent asset getter")
                    asset = "0x" + raw_asset[-40:].lower()
                    underlying = config["tokens"][chain].get(asset, {})
                    if (
                        underlying.get("symbol") not in {"USDS", "USDC", "USDT", "DAI"}
                        or underlying.get("decimals") != meta["underlying_decimals"]
                    ):
                        raise ValueError(
                            "Cash equivalent requires a reviewed dollar-stable underlying"
                        )
                    assets_at[asset_key] = asset
                assets = rpc.convert_to_assets(Chain(chain), Address.from_str(token), units, block)
                if not isinstance(assets, int) or assets < 0:
                    raise ValueError("Invalid cash-equivalent getter")
                amount = Decimal(assets) / 10 ** meta["underlying_decimals"]
                memo[key] = str(amount)
                result["getters"].append(
                    dict(
                        chain=chain,
                        token=token,
                        shares_raw=str(units),
                        block=block,
                        assets_raw=str(assets),
                        underlying=assets_at[asset_key],
                        underlying_decimals=meta["underlying_decimals"],
                    )
                )
            return memo[key]

        for chain, raw in evidence["chains"].items():
            tokens = config["tokens"][chain]
            for balance in raw.get("balances", []):
                meta = tokens[balance["token"]]
                if not meta.get("cash_vault"):
                    continue
                for name in ("opening", "closing"):
                    units = balance.get(name)
                    if units is None:
                        continue
                    key = ":".join((chain, balance["token"], balance["owner"], name))
                    result["balances"][key] = value(
                        chain, balance["token"], int(units), raw["pins"][name]["block"], meta
                    )
            for event in raw.get("events", []):
                meta = tokens[event["address"]]
                if not meta.get("cash_vault"):
                    continue
                key = f"{chain}:{event['tx_hash']}:{event['log_index']}"
                result["events"][key] = value(
                    chain, event["address"], int(event["data"], 16), event["block"], meta
                )
        result["evidence_hash"] = digest({k: v for k, v in result.items() if k != "evidence_hash"})
    return {**evidence, "cash_valuations": result}


def verified(evidence):
    result = evidence.get("cash_valuations", {})
    if result and (
        result.get("schema_version") != "cash-equivalent-values.v1"
        or result.get("evidence_hash")
        != digest({k: v for k, v in result.items() if k != "evidence_hash"})
    ):
        raise ValueError("Cash-equivalent valuation evidence changed")
    return result
