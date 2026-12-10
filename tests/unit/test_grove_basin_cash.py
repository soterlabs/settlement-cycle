from copy import deepcopy

import pytest

from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.normalize import allocation_basin as basin
from settle.revenue.entity.grove_sky_cash import USDS, classify_basin_cash
from settle.revenue.spark_onchain import topic


@pytest.mark.parametrize("with_proof", [True, False])
def test_basin_escrow_cash_requires_the_matching_owned_deposit(with_proof):
    vault = next(address for address, venue in basin.BASINS.items() if venue == "E_JTRSY_BASIN")
    tx = "0x" + "1" * 64
    leg = {
        "chain": "ethereum",
        "tx_hash": tx,
        "log_index": 1,
        "from": basin.HOLDER,
        "to": basin.ESCROW,
        "token": USDS,
        "line_id": "unclassified",
        "amount_usd": "-10",
    }
    cash = dict(
        address=USDS,
        topics=[TRANSFER_TOPIC0, topic(basin.HOLDER), topic(basin.ESCROW)],
        logIndex="0x1",
        data=f"0x{10**19:064x}",
    )
    deposit = dict(
        address=vault,
        topics=[
            basin.DEPOSIT,
            topic(USDS),
            topic(basin.HOLDER),
            topic(basin.HOLDER if with_proof else vault),
        ],
        logIndex="0x2",
        data=cash["data"] + f"{10**19:064x}",
    )
    before = deepcopy(leg)
    classify_basin_cash([leg], {tx: [cash, deposit]})
    if with_proof:
        assert leg["line_id"] == "allocation-changes"
        assert leg["classification_evidence"]["basin_event"] == f"ethereum:{tx}:2"
        assert leg["amount_usd"] == before["amount_usd"]
    else:
        assert leg == before
