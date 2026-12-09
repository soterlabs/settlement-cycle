"""Gross chain stocks, owned assets and Sky debt deductions must agree."""

from datetime import date
from decimal import Decimal as D

import pytest

from settle.domain.sde import SDEEntry, SDETable
from settle.revenue.entity import ownership
from settle.revenue.entity.build import balance_rows, row
from settle.revenue.entity.project import known
from settle.revenue.verification import canonical, digest
from tests.unit.test_entity_reporting import config, find


def fixture(monkeypatch, *, missing=False):
    table = SDETable(
        entries=(
            SDEEntry(
                prime_id="grove",
                venue_id="F",
                chain="ethereum",
                kind="fixed",
                cap_usd=None,
                pattern=None,
                start_date=date(2025, 1, 1),
                end_date=None,
            ),
            SDEEntry(
                prime_id="grove",
                venue_id="C",
                chain="ethereum",
                kind="capped",
                cap_usd=D(325),
                pattern=None,
                start_date=date(2025, 1, 1),
                end_date=date(2026, 3, 12),
            ),
        )
    )
    monkeypatch.setattr(ownership, "load_sde_table", lambda: table)
    c = config()
    c["venues"] = [dict(id=k, label=k, pricing_category="E") for k in ("F", "C", "O")]
    c["expected_sde_venues"] = ["F", "C"]
    native = dict(
        ownership_configuration_revision=digest(canonical(table)),
        positions={
            k: dict(closing=known(None if missing and k == "C" else v))
            for k, v in [("F", "200"), ("C", "500"), ("O", "100")]
        },
    )
    return c, native


def test_owned_assets_and_net_debt_use_closing_rules_not_whole_month_share(monkeypatch):
    c, native = fixture(monkeypatch)
    owned, sky = ownership.closing(c, native, date(2026, 1, 31))
    assert {k: v["value"] for k, v in owned.items()} == {"F": "0", "C": "175", "O": "100"}
    assert sky["value"] == "525"
    after, after_sky = ownership.closing(c, native, date(2026, 3, 31))
    assert after["C"]["value"] == "500" and after_sky["value"] == "200"
    c.update(
        noncash_venues=[],
        cash_venue_ids=[],
        ownership_pending=[],
        net_sky_direct_closing_stocks=True,
    )
    rows = balance_rows(
        None,
        {},
        date(2026, 1, 31),
        [row("measured-cash", "Cash", known("0"))],
        c,
        known("1000"),
        known("0"),
        owned,
        sky_direct_assets=sky,
    )
    assert find(rows, "assets.allocations")["value"] == "275"
    assert find(rows, "liabilities.sky")["value"] == "475"
    # Removing the same Sky slice on both sides cannot create equity.
    assert D(find(rows, "assets.allocations")["value"]) - D(
        find(rows, "liabilities.sky")["value"]
    ) == D(800) - D(1000)
    assert native["positions"]["F"]["closing"]["value"] == "200"


def test_missing_cap_gross_stock_is_not_a_zero_slice_or_msc_fallback(monkeypatch):
    c, native = fixture(monkeypatch, missing=True)
    owned, sky = ownership.closing(c, native, date(2026, 1, 31))
    assert owned["C"]["value"] is None and sky["value"] is None
    assert sky["status"] == "partial"
    c["expected_sde_venues"].append("LOST")
    with pytest.raises(ValueError, match="rules are missing"):
        ownership.closing(c, native, date(2026, 1, 31))
    c["expected_sde_venues"].pop()
    native["ownership_configuration_revision"] = "changed"
    with pytest.raises(ValueError, match="configuration differs"):
        ownership.closing(c, native, date(2026, 1, 31))


def test_an_absent_active_sky_position_cannot_produce_a_zero_debt_deduction(monkeypatch):
    c, native = fixture(monkeypatch)
    native["positions"].pop("F")
    _, sky = ownership.closing(c, native, date(2026, 1, 31))
    assert sky["value"] is None and sky["status"] == "partial"
