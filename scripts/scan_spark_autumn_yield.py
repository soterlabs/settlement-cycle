"""Rebuild closed-month Spark evidence with ETH_RPC (Ethereum archive endpoint)."""

import json
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from settle.revenue.cash_flow.collector import DEPOSIT, WITHDRAW
from settle.revenue.spark_rlusd_conversion import RLUSD

ALM = "0x1601843c5e9bc251a3272907010afa41fa18347e"
PAU = "0x8d719a830b00e5571db00d173505cd56c0ec224a"
VAULT = "0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe"
MANAGER = "0x000000000004444c5dc75cb358380d2e3de08a90"
USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
POOL = "0x9035721b23481db3888fd201b9c2b26dbc3af60258bca65e669f2ed98dc8eb4f"
ROUTER = "0x66a9893cc07d91d95644aedd05d03f95e1dba8af"
BOUNDS = [26093737, 26316188, 26531541]


def topic(addr):
    return "0x" + addr[2:].zfill(64)


def rpc(method, args):
    for _ in range(3):
        try:
            response = requests.post(
                os.environ["ETH_RPC"],
                json=dict(jsonrpc="2.0", id=1, method="eth_" + method, params=args),
                timeout=30,
            )
            return response.json()["result"]
        except (requests.RequestException, ValueError, KeyError):
            continue
    raise RuntimeError(f"Ethereum {method} failed")


def logs(addr, topics):
    def fetch(args):
        t, n = args
        return rpc(
            "getLogs",
            [
                {
                    "fromBlock": hex(n),
                    "toBlock": hex(min(n + 9999, BOUNDS[-1])),
                    "address": addr,
                    "topics": t,
                }
            ],
        )

    with ThreadPoolExecutor(5) as pool:
        return [
            event
            for batch in pool.map(
                fetch, [(t, n) for t in topics for n in range(BOUNDS[0] + 1, BOUNDS[-1] + 1, 10000)]
            )
            for event in batch
        ]


def stock(n):
    def call(data):
        return int(rpc("call", [dict(to=VAULT, data=data), hex(n)]), 16)

    shares = call("0x70a08231" + topic(PAU)[2:])
    return [n, shares, call("0x07a2d13a" + hex(shares)[2:].zfill(64))]


def extract(stocks, vault, swaps, transfers, *, asset=RLUSD):
    legs = defaultdict(list)
    for x in transfers:
        if set(x["topics"][1:]) == {topic(ALM), topic(MANAGER)}:
            amount = int(x["data"], 16) * (-1 if x["topics"][1] == topic(ALM) else 1)
            legs[x["transactionHash"], x["address"], amount].append(int(x["logIndex"], 16))

    def event(x):
        return [int(x["blockNumber"], 16), x["transactionHash"], int(x["logIndex"], 16)]

    records = []
    for x in sorted(swaps, key=event):
        block, tx, index = event(x)
        a, b = [
            int.from_bytes(bytes.fromhex(x["data"][2 + j : 66 + j]), "big", signed=True)
            for j in [0, 64]
        ]
        first, second = legs[tx, asset, a], legs[tx, USDS, b]
        candidates = [
            (i, j) for i in first for j in second if min(i, j) > index and abs(i - j) == 1
        ]
        if candidates:
            i, j = min(candidates)
            first.remove(i)
            second.remove(j)
            records.append([block, tx, index, i, j, a, b])
    flows = []
    for x in sorted(vault, key=event):
        sign = 1 if x["topics"][0] == DEPOSIT else -1
        flows.append(
            [*event(x), sign * int(x["data"][2:66], 16), sign * int(x["data"][66:130], 16)]
        )
    return dict(stocks=stocks, flows=flows, swaps=records)


if __name__ == "__main__":
    data = extract(
        [stock(n) for n in BOUNDS],
        logs(VAULT, [[DEPOSIT, None, topic(PAU)], [WITHDRAW, None, None, topic(PAU)]]),
        logs(MANAGER, [[SWAP, POOL, topic(ROUTER)]]),
        [
            x
            for token in (RLUSD, USDS)
            for x in logs(
                token,
                [[TRANSFER, topic(ALM), topic(MANAGER)], [TRANSFER, topic(MANAGER), topic(ALM)]],
            )
        ],
    )
    Path("src/settle/revenue/spark_autumn_yield.json").write_text(
        json.dumps(data, separators=(",", ":")).replace("],[", "],\n[") + "\n"
    )
