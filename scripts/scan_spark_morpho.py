"""Reproduce the reviewed Spark Blue Chip USDT and Base Merkl evidence with ETH_RPC and BASE_RPC."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.scan_spark_autumn_yield import ALM, TRANSFER, rpc, topic
from settle.revenue.spark_onchain import BASE_ALM, MORPHO, market_price
from settle.revenue.spark_treasury import OPS
from settle.revenue.verification import digest

USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"
BLOCKS = {
    3: 24781026,
    4: 24996367,
    5: 25218797,
    6: 25433938,
    7: 25656292,
    8: 25878704,
    9: 26093737,
    10: 26316188,
    11: 26531541,
}
VAULTS = {
    "S11": ("0xc7cdcfdefc64631ed6799c95e3b110cd42f2bd22", range(4, 7)),
    "S65": ("0xb0c424116172b55cbb6dd3136f5989f7959e5b91", range(6, 12)),
}


def stock(token, owner, b):
    def call(data):
        return int(rpc("call", [dict(to=token, data=data), hex(b)]), 16)

    shares = call("0x70a08231" + topic(owner)[2:])
    if token == MORPHO["base"] or not shares:
        return shares
    return call("0x07a2d13a" + hex(shares)[2:].zfill(64))


def vault_record(token, start, end, logs):
    rows = sorted(
        (
            int(x["blockNumber"], 16),
            x["transactionHash"],
            int(x["logIndex"], 16),
            int(x["data"], 16) * (1 if x["topics"][1] == topic(ALM) else -1),
        )
        for x in logs
        if start < int(x["blockNumber"], 16) <= end
    )
    if len({r[:3] for r in rows}) != len(rows) or not rows:
        raise ValueError("Missing or duplicate principal transfers")
    return dict(
        vault=token,
        start=start,
        end=end,
        opening=stock(token, ALM, start),
        closing=stock(token, ALM, end),
        net=sum(r[-1] for r in rows),
        count=len(rows),
        digest=digest(rows),
    )


def collect(token, start, end):
    def read(pair):
        n, (a, b) = pair
        return rpc(
            "getLogs",
            [
                dict(
                    address=USDT,
                    fromBlock=hex(n),
                    toBlock=hex(min(n + 9999, end)),
                    topics=[TRANSFER, topic(a), topic(b)],
                )
            ],
        )

    with ThreadPoolExecutor(5) as pool:
        return [
            x
            for batch in pool.map(
                read,
                [
                    (n, t)
                    for n in range(start + 1, end + 1, 10000)
                    for t in [(ALM, token), (token, ALM)]
                ],
            )
            for x in batch
        ]


def base():
    token = MORPHO["base"]

    def event(tx, src, dst):
        r = rpc("getTransactionReceipt", [tx])
        [event_log] = [
            x
            for x in r["logs"]
            if x["address"] == token and x["topics"] == [TRANSFER, topic(src), topic(dst)]
        ]
        ts = int(rpc("getBlockByNumber", [r["blockNumber"], False])["timestamp"], 16)
        return dict(
            tx=tx,
            log=int(event_log["logIndex"], 16),
            units=int(event_log["data"], 16),
            timestamp=ts,
            src=src,
            dst=dst,
            quote=market_price("ethereum:" + MORPHO["ethereum"], ts),
        )

    reward = event(
        "0x9d9da198b576e7c93f34348901d9b74cdb3ca9f17006dd6246998668a8108df8",
        "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae",
        BASE_ALM,
    )
    move = event(
        "0x6f3cd00d0790ff0ba128ea5b3bcda787bf5e68fc4be106cb3a30fdb51e174fcb", BASE_ALM, OPS
    )
    marks = {
        str(n): market_price(
            "ethereum:" + MORPHO["ethereum"],
            int(rpc("getBlockByNumber", [hex(n), False])["timestamp"], 16),
        )
        for n in (64464121, 67920121)
    }
    return dict(
        reward=reward,
        move=move,
        marks=marks,
        ops={str(b): stock(token, OPS, b) for b in (53350926, 64464121, 67920121)},
    )


def scan(fetch=collect):
    data = {}
    for vid, (token, months) in VAULTS.items():
        logs = fetch(token, BLOCKS[min(months) - 1], BLOCKS[max(months)])
        for m in months:
            data.setdefault(f"2026-{m:02d}", {})[vid] = vault_record(
                token, BLOCKS[m - 1], BLOCKS[m], logs
            )
    from unittest.mock import patch

    with patch.dict(os.environ, ETH_RPC=os.environ["BASE_RPC"]):
        return dict(vaults=data, base=base())


if __name__ == "__main__":
    Path("src/settle/revenue/spark_morpho_review.json").write_text(
        json.dumps(scan(), indent=2) + "\n"
    )
