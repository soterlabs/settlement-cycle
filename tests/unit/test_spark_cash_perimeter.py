from copy import deepcopy
from decimal import Decimal

import pytest

from settle.revenue.cash_flow.cash_perimeter import SUSDS_WALLETS, metrics_with_perimeter
from settle.revenue.cash_flow.model import amount, metric
from settle.revenue.verification import digest


def test_pinned_susds_and_bridge_cash_use_both_dates_and_preserve_missing_coverage():
    document = {
        "cutoff": "2026-01-31",
        "balance_witnesses": {
            "ethereum": {
                "pins": {
                    "opening": {"block": 1, "before_genesis": False},
                    "closing": {"block": 2, "before_genesis": False},
                }
            }
        },
    }
    bridge = {
        "cutoff": "2026-01-31",
        "status": "partial",
        "pins": {"ethereum": {"block": 2}},
        "known_value": "8",
        "routes": {"cctp_v1": {"value": "8", "claims": {"message": "8"}}},
    }
    bridge["evidence_hash"] = digest(bridge)
    assets = {
        wallet: {"shares": str(2 * 10**18), "assets": str(3 * 10**18)} for wallet in SUSDS_WALLETS
    }
    proof = {
        "opening": {"cutoff": "2025-12-31", "ethereum_block": 1, "holdings": None, "bridge": None},
        "closing": {
            "cutoff": "2026-01-31",
            "ethereum_block": 2,
            "holdings": assets,
            "bridge": bridge,
        },
    }
    metrics = {
        "opening-cash": metric("50"),
        "closing-cash": metric("100"),
        "net-cash-change": metric("60"),
    }
    result = metrics_with_perimeter(metrics, document, proof)
    for cell, expected in {
        "opening-cash": 50,
        "closing-cash": 120,
        "cash-in-transit": 8,
        "measured-cash": 120,
        "measured-change": 70,
        "reconciliation-gap": 10,
    }.items():
        assert amount(result[cell]) == Decimal(expected)
        assert result[cell]["status"] == "partial"

    invalid = deepcopy(proof)
    invalid["closing"]["ethereum_block"] = 3
    with pytest.raises(ValueError, match="cutoff"):
        metrics_with_perimeter(metrics, document, invalid)
