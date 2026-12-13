from decimal import Decimal

import pytest

from settle.revenue.spark_staked_sky import attach


def test_sky_uses_only_exact_reviewed_block_and_cutoff():
    doc = dict(cutoff="2026-01-30", pins={"ethereum": {"block": 1}}, reads=[], extra_assets={})
    attach(doc)
    assert not doc["extra_assets"]
    doc["cutoff"] = "2026-01-31"
    with pytest.raises(ValueError, match="block mismatch"):
        attach(doc)
    doc["pins"]["ethereum"]["block"] = 24358292
    attach(doc)
    cell = doc["extra_assets"]["staked_sky"]
    assert Decimal(cell["value"]) == 4132137 * Decimal("0.06099")
    assert cell["quality"] == "estimate"
    assert cell["read_indices"] == list(range(len(doc["reads"]))) == [0, 1, 2, 3]
    assert round(Decimal(doc["extra_assets"]["devco_sky"]["value"]), 2) == Decimal("6774.57")
    assert round(Decimal(doc["extra_assets"]["controlled_wsteth"]["value"]), 2) == Decimal(
        "329533.45"
    )


def test_ops_cash_out_of_reserve_tokens_is_held_as_underlying():
    doc = dict(
        cutoff="2026-02-28", pins={"ethereum": {"block": 24558867}}, reads=[], extra_assets={}
    )
    attach(doc)
    assert round(Decimal(doc["extra_assets"]["ops_underlyings"]["value"]), 2) == Decimal("38218.68")
