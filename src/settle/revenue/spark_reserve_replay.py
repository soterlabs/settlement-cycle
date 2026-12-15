"""Reconcile reviewed treasury receipts and reserve conversions without changing MSC."""

import json
from calendar import monthrange
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from importlib.resources import files

from .verification import digest

USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
RESERVE = "reserve_nonstable"


def _ops_value(snapshot):
    # These direct underlying tokens are already held on the balance sheet.
    return sum(
        D(units) * D(price) / 10 ** (16 if asset in {"WBTC", "LBTC"} else 26)
        for asset, (units, price) in snapshot["ops"]["assets"].items()
    )


def _mark(mark, receipt):
    for field in ("tx", "coin", "token", "dst", "block"):
        if mark[field] != receipt[field]:
            raise ValueError("Treasury receipt identity changed")
    if D(mark["units"]) != D(receipt["units"]):
        raise ValueError("Treasury receipt units changed")
    if "pair" in mark:
        if mark["open_ms"] != receipt["timestamp"] // 60 * 60000:
            raise ValueError("Incorrect reward candle")
        price = D(mark["price"])
    elif "eth" in mark:
        price = D(mark["eth"]) * mark["ratio"] / 10**26
    else:
        price = D(mark["raw"]) / 10**8
    if price <= 0:
        raise ValueError("Invalid treasury price")
    return price * D(receipt["units"])


def monthly(doc):
    day = date.fromisoformat(doc["cutoff"])
    if day.year != 2026 or day.month > 10 or day.day != monthrange(day.year, day.month)[1]:
        return None
    root = files(__package__)
    month = doc["cutoff"][:7]
    history = json.loads(root.joinpath("spark_reserve_replay.json").read_text())
    stocks = json.loads(root.joinpath("spark_staked_sky.json").read_text())
    closing = stocks[month]
    opening = stocks.get(f"2026-{day.month - 1:02}")
    if closing["block"] != doc["closing_pins"]["ethereum"] or (
        opening and opening["block"] != doc["opening_pins"]["ethereum"]
    ):
        raise ValueError("Mismatched Ops inventory cutoff")
    with localcontext() as ctx:
        ctx.prec = 100
        prior = history.get(f"2026-{day.month - 1:02}", {}).get("close", {})
        inputs = history.get(month)
        # October carries the restated September opening into the existing
        # October close. No extension of the Jan-Sep receipt or savings policy.
        if day.month <= 9 and not inputs:
            raise ValueError("Missing reviewed reserve month")
        if inputs:
            result = _replay(doc["treasury"], inputs, opening, closing)
        else:
            result = {"fees": {}, "rewards": {}, "gains": {}, "proof": "opening_only"}
        result["proof"] = digest([result["proof"], prior])
        prices = (inputs or {}).get("close", {})
        result["closing"] = {}
        for name in ("morpho", "morpho_base", "avax"):
            pair = "AVAXUSDT" if name == "avax" else "MORPHOUSDT"
            source = doc["treasury"]["gains"][name]
            bridge = source["inventory_bridge"]
            adjustment = D(0)
            if prices:
                if D(prices[pair]) <= 0:
                    raise ValueError("Invalid closing price")
                marked = D(bridge["closing_units"]) * D(prices[pair])
                result["closing"][name] = str(marked)
                adjustment += marked - D(bridge["closing_value"])
            if prior:
                adjustment -= D(bridge["opening_units"]) * D(prior[pair]) - D(
                    bridge["opening_value"]
                )
            # The MORPHO income item already consolidates Base.
            key = "morpho" if name == "morpho_base" else name
            current = result["gains"].get(key, doc["treasury"]["gains"][key]["value"])
            result["gains"][key] = str(D(current) + adjustment)
        return result


def _replay(treasury, inputs, opening, closing):
    marks = inputs["marks"].copy()
    bridge = treasury["gains"][RESERVE]["inventory_bridge"]
    proceeds = D(0)
    seen = set()
    for sale in inputs["sales"]:
        if (
            sale["tx"] in seen
            or sale["token"] != USDS
            or int(sale["cash_raw"]) <= 0
            or int(sale["units_raw"]) <= 0
            or sale["log"] == sale["out_log"]
            or sale["asset"] == USDS
        ):
            raise ValueError("Invalid Ops sale")
        if not opening or not (opening["block"] < sale["block"] <= closing["block"]):
            raise ValueError("Ops sale outside review period")
        seen.add(sale["tx"])
        proceeds += D(sale["cash_raw"]) / 10**18
    start = D(bridge["opening_value"]) + (_ops_value(opening) if opening else 0)
    end = D(bridge["closing_value"]) + _ops_value(closing)
    result = {
        "proof": digest([inputs, opening, closing]),
        "gains": {},
        "fees": {},
        "rewards": {},
        "ops_opening": str(start),
        "ops_closing": str(end),
        "proceeds": str(proceeds),
    }
    for family, key in (("fees", RESERVE), ("rewards", "morpho"), ("rewards", "avax")):
        old = treasury[family][key]
        if old.get("status") not in {"available", "partial"} or D(
            old.get("direct_alm_receipts_usd", "0")
        ):
            raise ValueError("Treasury receipt coverage changed")
        value = D(0)
        for receipt in old["receipts"]:
            mark = marks.pop(receipt["identity"], None)
            if not mark:
                raise ValueError("Unreviewed treasury receipt")
            value += _mark(mark, receipt)
        result[family][key] = str(value)
        # Repricing an in-kind receipt changes the gain by the opposite amount.
        # Reserve redemptions keep their basis until actual sale. Count all
        # proceeds once, including the WETH sales already in the old bridge.
        result["gains"][key] = str(
            end - start + proceeds - value
            if key == RESERVE
            else D(treasury["gains"][key]["value"]) + D(old["value"]) - value
        )
    if marks:
        raise ValueError("Missing treasury receipt")
    wallet = closing["wallets"]
    if (
        int(wallet["eth"]) <= 0
        or not 0 < closing["open_ms"] // 1000 + 60 - wallet["updated"] <= 7200
    ):
        raise ValueError("Invalid closing Chainlink price")
    result["eth_usd"] = str(D(wallet["eth"]) / 10**8)
    return result


def projected(document, family, name):
    raw = document.get("treasury", {}).get(family, {}).get(name, {})
    replay = document.get("reserve_replay")
    if replay and name in replay[family]:
        return {
            **raw,
            "value": replay[family][name],
            "quality": "estimate",
            "basis": "Reviewed sweep-block and receipt-minute prices, Ops inventory and verified proceeds",
        }
    return raw


def translate_interest(row, replay, *, supply=False):
    """D-133. Use the same closing ETH quote on both interest flows, never on principal."""
    if not replay or "eth_usd" not in replay or row.get("status") != "available":
        return row
    series = row["reconciliation"] if supply else row
    with localcontext() as ctx:
        ctx.prec = 100
        value = D(series["interest_units"]) * D(replay["eth_usd"])
    return {
        **row,
        "value": str(value),
        "translation_policy": "reviewed_month_end_chainlink",
        "basis": "ETH interest units at Chainlink month-end ETH/USD",
        "closing_eth_usd": replay["eth_usd"],
        "daily_translation_value": row["value"],
    }
