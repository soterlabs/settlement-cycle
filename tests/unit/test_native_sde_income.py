"""Keep the contractual MSC income split separate from full beneficial ownership."""

from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from settle.compute.prime_agent_revenue import _capped_sd_revenue_daily_resolved
from settle.domain.sde import SDEEntry
from settle.revenue.entity.sde_income import daily_basis


def fixture():
    entry = SDEEntry(
        prime_id="grove",
        venue_id="E8",
        chain="ethereum",
        kind="capped",
        cap_usd=D(300),
        pattern=None,
        start_date=date(2025, 1, 1),
        end_date=None,
    )
    config = dict(
        prime="grove", sde_income_allocation_basis={"E8": "original_msc_daily_wallet_D276"}
    )
    frame = pd.DataFrame(
        [
            dict(
                block_date=date(2026, 1, n),
                wallet_value=D(400),
                pending_value=D(100),
                uncapped_value=D(500),
                cum_value=D(300),
            )
            for n in (1, 2)
        ]
    )
    return config, NS(id="E8"), entry, frame


def test_original_wallet_denominator_does_not_discard_pending_assets_or_copy_profit():
    config, venue, entry, frame = fixture()
    original = frame.copy(deep=True)
    values, rule = daily_basis(config, venue, entry, frame)
    sky, share = _capped_sd_revenue_daily_resolved(
        values, D(100), entry, NS(start=date(2026, 1, 1), end=date(2026, 1, 31)), D(500)
    )
    assert sky == 75 and share == D(".75")
    assert rule == "original_msc_daily_wallet_D276"
    pd.testing.assert_frame_equal(frame, original)
    assert values.iloc[0]["pending_value"] == 100


def test_other_venues_do_not_adopt_wallet_basis_implicitly():
    config, venue, entry, frame = fixture()
    config["sde_income_allocation_basis"] = {}
    values, rule = daily_basis(config, venue, entry, frame)
    assert values is frame and rule is None
    config["sde_income_allocation_basis"] = {"E8": "use_reference_output"}
    with pytest.raises(ValueError, match="Unreviewed"):
        daily_basis(config, venue, entry, frame)


def test_inconsistent_ownership_proof_cannot_determine_a_sky_income_share():
    config, venue, entry, frame = fixture()
    frame.loc[0, "uncapped_value"] = D(501)
    with pytest.raises(ValueError, match="do not reconcile"):
        daily_basis(config, venue, entry, frame)
