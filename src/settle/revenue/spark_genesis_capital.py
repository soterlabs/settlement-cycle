"""Spark's fixed genesis funding, supported by exact USDS transfer receipts.

Atlas classifies the advances as part of the $25m genesis allocation. Receipt
evidence proves payment, not a general rule that treasury inflows are capital.
Only newly collected reporting snapshots use this source.
"""

from decimal import Decimal

USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
BOOTSTRAP = "0xd8507ef0a59f37d15b5d7b630fa6eea40ce4afdd"
REWARDS = "0x6fe588fdcc6a34207485cc6e47673f59ccedf92b"
SUBPROXY = "0x3300f198988e4c9c63f75df86de36421f06af8c4"
TRANSFERS = (
    ("0xa9dcf9c81e8a7d05588898b443ad8c7b9b1160ab214515f2013918abdcbca4e5", BOOTSTRAP, REWARDS, 1),
    (
        "0x7bfd850315fd9ff44452a98dff0dad6c9df5fa3228919e091064e70de09c7e89",
        BOOTSTRAP,
        REWARDS,
        1_999_999,
    ),
    (
        "0xf35cf30b6e991ef602acb901b5d4b931d46091360b335fa5cba6aa28188abbd9",
        BOOTSTRAP,
        REWARDS,
        2_400_000,
    ),
    (
        "0x666eb7807c1b4098f9b91658eb008e8931063c5050e4dbe28bd6fac3a2948d02",
        "0x" + "0" * 40,
        SUBPROXY,
        20_600_000,
    ),
)


def amount(proofs, closing_block):
    from .cash_flow.collector import TRANSFER

    if len(proofs) != len(TRANSFERS):
        raise ValueError("Incomplete genesis evidence")
    total = 0
    for (tx, sender, recipient, value), proof in zip(TRANSFERS, proofs, strict=True):
        receipt, block = proof["receipt"], proof["block"]
        if (
            receipt["transactionHash"].lower() != tx
            or receipt["status"] != "0x1"
            or receipt["blockHash"] != block["hash"]
            or receipt["blockNumber"] != block["number"]
        ):
            raise ValueError("Invalid genesis receipt")
        logs = [
            log
            for log in receipt["logs"]
            if log["address"].lower() == USDS
            and len(log["topics"]) == 3
            and log["topics"][0].lower() == TRANSFER
            and log["topics"][1][-40:].lower() == sender[2:]
            and log["topics"][2][-40:].lower() == recipient[2:]
            and int(log["data"], 16) == value * 10**18
        ]
        if len(logs) != 1:
            raise ValueError("Exact genesis transfer missing or duplicated")
        if int(block["number"], 16) <= closing_block:
            total += value
    return total


def collect(closing_block, rpc):
    try:
        proofs = []
        for tx, *_ in TRANSFERS:
            receipt = rpc("ethereum", "eth_getTransactionReceipt", [tx])
            block = rpc("ethereum", "eth_getBlockByNumber", [receipt["blockNumber"], False])
            block = {key: block[key] for key in ("number", "hash", "timestamp")}
            proofs.append(dict(receipt=receipt, block=block))
        return dict(
            status="available",
            value=str(amount(proofs, closing_block)),
            quality="supported",
            proofs=proofs,
            basis="Genesis allocation including Atlas advances A.2.8.2.2.2.7.4.1 and .2",
        )
    except Exception as error:
        return dict(status="unavailable", value=None, reason=type(error).__name__)


def validate(row, closing_block):
    if row["status"] == "unavailable" and row["value"] is None:
        return
    if (
        row["status"] != "available"
        or row.get("quality") != "supported"
        or Decimal(row["value"]) != amount(row["proofs"], closing_block)
    ):
        raise ValueError("Genesis amount differs from transfer evidence")
