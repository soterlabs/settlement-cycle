from copy import deepcopy

import pytest

from settle.revenue.cash_flow.collector import TRANSFER
from settle.revenue.spark_genesis_capital import TRANSFERS, USDS, amount, collect, validate


def proofs():
    out = []
    for n, (tx, sender, recipient, value) in enumerate(TRANSFERS, 1):
        block = dict(number=hex(n), hash="0x" + str(n) * 64)
        out.append(
            dict(
                block=block,
                receipt=dict(
                    transactionHash=tx,
                    status="0x1",
                    blockHash=block["hash"],
                    blockNumber=hex(n),
                    logs=[
                        dict(
                            address=USDS,
                            topics=[
                                TRANSFER,
                                "0x" + sender[2:].zfill(64),
                                "0x" + recipient[2:].zfill(64),
                            ],
                            data=hex(value * 10**18),
                        )
                    ],
                ),
            )
        )
    return out


def test_genesis_includes_test_transfer_once_and_respects_cutoff():
    p = proofs()
    assert [amount(p, b) for b in range(5)] == [0, 1, 2_000_000, 4_400_000, 25_000_000]
    validate(dict(status="available", value="25000000", quality="supported", proofs=p), 4)


@pytest.mark.parametrize(
    "kind", ["duplicate", "wrong_sender", "failed", "wrong_block", "missing", "wrong_amount"]
)
def test_genesis_rejects_bad_evidence(kind):
    p = deepcopy(proofs())
    r = p[0]["receipt"]
    if kind == "duplicate":
        r["logs"] *= 2
    elif kind == "wrong_sender":
        r["logs"][0]["topics"][1] = "0x" + "0" * 64
    elif kind == "failed":
        r["status"] = "0x0"
    elif kind == "wrong_block":
        r["blockHash"] = "0x" + "0" * 64
    elif kind == "missing":
        p.pop()
    else:
        r["logs"][0]["data"] = hex(2 * 10**18)
    with pytest.raises(ValueError):
        amount(p, 4)


def test_unavailable_rpc_does_not_invent_zero_capital():
    def failed(*args):
        raise ValueError("provider failure")

    result = collect(4, failed)
    assert result["status"] == "unavailable" and result["value"] is None
    validate(result, 4)
