"""Reproduce the Spark execution ledger using an Ethereum archive ETH_RPC."""

import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.scan_spark_autumn_yield import (
    ALM,
    MANAGER,
    ROUTER,
    SWAP,
    TRANSFER,
    USDS,
    extract,
    rpc,
    topic,
)
from settle.extract.uniswap_v4 import keccak256
from settle.revenue.spark_conversions import FILE
from settle.revenue.spark_susds_evidence import proof
from settle.revenue.verification import digest

END = dict(
    zip(
        [
            "2025-12-31",
            "2026-01-31",
            "2026-02-28",
            "2026-03-31",
            "2026-04-30",
            "2026-05-31",
            "2026-06-30",
            "2026-07-31",
            "2026-08-31",
            "2026-09-30",
            "2026-10-31",
            "2026-11-30",
            "2026-12-08",
        ],
        [
            24136052,
            24358292,
            24558867,
            24781026,
            24996367,
            25218797,
            25433938,
            25656292,
            25878704,
            26093737,
            26316188,
            26531541,
            26588909,
        ],
        strict=True,
    )
)
FIRST, LAST = min(END.values()) + 1, max(END.values())
SUSDS = "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd"
PYUSD = "0x6c3ea9036406852006290770bedfcaba0e23a0e8"
CURVE_S = "0x00836fe54625be242bcfa286207795405ca4fd10"
CURVE_P = "0xa632d59b9b804a956bfaa9b48af3a1b74808fc1f"
POOL = "0xe63e32b2ae40601662f760d6bf5d771057324fbd97784fe1d3717069f7b75d45"


def period(block):
    if not FIRST <= block <= LAST:
        raise ValueError("Outside reviewed window")
    return next(d for d, b in END.items() if block <= b)


def convert(event, shares):
    data = "0x07a2d13a" + f"{shares:064x}"
    return int(rpc("call", [dict(to=SUSDS, data=data), event["blockNumber"]]), 16)


def curve_trade(x, price):
    i, a, j, b = [int(x["data"][2 + k : 66 + k], 16) for k in range(0, 256, 64)]
    if {i, j} != {0, 1} or min(a, b) <= 0:
        raise ValueError("Unexpected Curve leg")
    units, cash = (b, -a) if i else (-a, b)
    if x["address"] == CURVE_S:
        value = price(x, abs(units))
        return "sUSDS", units, value if i else -value, cash * 10**12
    if x["address"] != CURVE_P:
        raise ValueError("Unknown pool")
    return "PYUSD", units, units * 10**12, cash


def assemble(curve, py, uni, price=convert):
    groups = defaultdict(list)
    april = []

    def add(asset, venue, row):
        if row[-1] * row[-2] >= 0:
            raise ValueError("Invalid signed amounts")
        groups[period(row[0]), asset, venue].append(row)

    def parse(x):
        block = int(x["blockNumber"], 16)
        tx = x["transactionHash"]
        if x["address"] == CURVE_S and period(block) == "2026-04-30":
            return tx
        asset, units, value, cash = curve_trade(x, price)
        return asset, [block, tx, int(x["logIndex"], 16), units, value, cash]

    with ThreadPoolExecutor(4) as pool:
        for record in pool.map(parse, curve):
            if isinstance(record, str):
                april.append(record)
            else:
                add(record[0], "Curve", record[1])
    if sorted(april) != sorted(x["tx"] for x in proof()["curve"]):
        raise ValueError("Mismatch with previously recognized April trades")
    swaps = [
        x for x in uni if x["address"] == MANAGER and x["topics"][:3] == [SWAP, POOL, topic(ROUTER)]
    ]
    legs = py + [x for x in uni if x["address"] == USDS]
    records = extract([], [], swaps, legs, asset=PYUSD)["swaps"]
    txs = {e["transactionHash"] for e in py}
    if sum(x["transactionHash"] in txs for x in swaps) != len(records):
        raise ValueError("Unmatched ALM swap")
    for block, tx, index, i, j, a, b in records:
        add("PYUSD", "Uniswap v4", [block, tx, index, i, j, a * 10**12, b])
    trades = {}
    for (date, asset, venue), rows in sorted(groups.items()):
        if len({(r[1], r[2]) for r in rows}) != len(rows):
            raise ValueError("Duplicate swap")
        trades.setdefault(date, {}).setdefault(asset, {})[venue] = dict(
            count=len(rows),
            asset_wei=str(sum(r[-2] for r in rows)),
            cash_wei=str(sum(r[-1] for r in rows)),
            events_sha256=digest(sorted(rows)),
        )
    return dict(ethereum_cutoffs=END, trades=trades)


def scan():
    def logs(addr, topics, windows=None):
        if windows is None:
            windows = range(FIRST, LAST + 1, 10000)

        def fetch(n):
            return rpc(
                "getLogs",
                [
                    dict(
                        address=addr,
                        topics=topics,
                        fromBlock=hex(max(n, FIRST)),
                        toBlock=hex(min(n + 9999, LAST)),
                    )
                ],
            )

        with ThreadPoolExecutor(4) as pool:
            return [x for batch in pool.map(fetch, windows) for x in batch]

    sigs = [
        "0x" + keccak256(f"TokenExchange(address,{kind},uint256,{kind},uint256)".encode()).hex()
        for kind in ("int128", "uint256")
    ]
    curve = logs([CURVE_S, CURVE_P], [sigs, topic(ALM)])
    a, b = topic(ALM), topic(MANAGER)
    py = logs(PYUSD, [TRANSFER, a, b]) + logs(PYUSD, [TRANSFER, b, a])
    windows = sorted({int(x["blockNumber"], 16) // 10000 * 10000 for x in py})
    uni = logs(MANAGER, [SWAP, POOL, topic(ROUTER)], windows) + logs(
        USDS, [TRANSFER, [a, b], [a, b]], windows
    )
    return assemble(curve, py, uni)


if __name__ == "__main__":
    Path("src/settle/revenue", FILE).write_text(json.dumps(scan(), indent=2) + "\n")
