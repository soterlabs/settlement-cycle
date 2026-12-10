"""Unit tests for the accrual-basis sky_total (settlement-preview view)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from settle.compute.sky_total_accrual import (
    compute_sky_total_accrual,
    render_summary,
)
from settle.domain import Month


def _seed_prime(root: Path, prime: str, label: str, *, sky="0", par="0",
                ar="0", dr="0", cp="0", gar="0", sde="0") -> None:
    d = root / "settlements" / prime / label
    d.mkdir(parents=True)
    (d / "provenance.json").write_text(json.dumps({"results": {
        "sky_revenue": sky, "prime_agent_revenue": par, "agent_rate": ar,
        "distribution_rewards": dr, "chronicle_points": cp, "gar": gar,
        "sde_revenue": sde,
    }}))


def _seed_non_msc(root: Path, label: str, income: str, expense: str) -> None:
    d = root / "settlements" / "non_msc" / label
    d.mkdir(parents=True)
    (d / "provenance.json").write_text(json.dumps({
        "results": {"total_income": income, "total_expense": expense},
        "warnings": [],
    }))


def _july_repo(tmp_path: Path) -> Path:
    """The real July 2026 headline components (repo artifacts as of the
    2026-08-07 freeze)."""
    L = "2026-07"
    # par chosen so sv = par − (sky − sde) = 2,846,721.64
    _seed_prime(tmp_path, "spark", L, sky="5750694.26", par="8602620.66",
                ar="131173.46", dr="943409.92", sde="-5204.76")
    _seed_prime(tmp_path, "grove", L, sky="8003550.333979755082216437838",
                par="9567309.227536337846180999",  # sv = 1,563,758.89 (approx)
                ar="72023.79", dr="28898.24", cp="13102.0781773722182089824",
                sde="0.088")
    _seed_prime(tmp_path, "obex", L, sky="1761245.42", par="2525980.11",
                ar="71996.70", sde="0")
    _seed_prime(tmp_path, "osero", L, sky="496.99", par="390.30",
                ar="12094.56", dr="54.87", sde="0")
    _seed_prime(tmp_path, "keel", L, sky="0", par="0", ar="32003.53", dr="4227.11")
    # skybase provenance carries the POST-freeze gar (105,174.26); the
    # config gar_in_dv pin must swap the frozen 152,255.89 back in.
    _seed_prime(tmp_path, "skybase", L, sky="0", par="0", ar="37629.25",
                dr="95303.38", gar="105174.26")
    # The REAL July artifact values (settlements/non_msc/2026-07) — a
    # hand-tuned literal would let the freeze assertion pass while the
    # pipeline emitted something else.
    _seed_non_msc(tmp_path, L, "15638940.230161597548",
                  "19219232.42222744613186680462")
    return tmp_path


_JULY_CFG = {
    "accrual_primes": ["spark", "grove", "obex", "osero", "keel", "skybase"],
    "allocator_ilks": {"spark": "x", "grove": "x", "obex": "x",
                       "grove_pau": "x", "osero": "x"},
    "msc_preview": {"2026-07": {
        "spark":   {"mint": 9465419, "send": 4442924, "dv_adj": -41908,
                    "sv_adj": 563527, "sky_adj": 304476},
        "grove":   {"mint": 9685438, "send": 1808084, "sv_adj": 52429,
                    "sky_adj": 65701, "send_credit": 77872},
        "obex":    {"mint": 2535968, "send": 916736, "dv_adj": -2601,
                    "sv_adj": 82606, "sky_adj": -72618},
        "osero":   {"mint": 497, "send": 12043},
        "keel":    {"mint": 0, "send": 35328, "dv_adj": -903},
        "skybase": {"mint": 0, "send": 374489, "dv_adj": 89300,
                    "gar_in_dv": 152255.89},
    }},
}


def test_july_2026_reproduces_frozen_sheet(tmp_path):
    """MSC net 14,097,718 and SNR 10,517,425.81 (the sheet's 10,517,426
    at whole-dollar display) from the pinned MSC#11 preview + the real
    July non-MSC artifact values."""
    root = _july_repo(tmp_path)
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    assert r.total_mint == Decimal("21687322")
    assert r.total_send == Decimal("7589604")
    assert r.msc_net == Decimal("14097718")
    assert r.sky_net_revenue.quantize(Decimal("0.01")) == Decimal("10517425.81")
    # No cross-check warnings: every pinned figure within $2 of derived.
    assert not [w for w in r.warnings if "pinned" in w], r.warnings


def test_gar_in_dv_pin_makes_frozen_snr_reproducible(tmp_path):
    """The skybase report carries the post-freeze GAR (105,174.26); the
    config pin swaps the at-freeze value (152,255.89) back into the DV so
    re-runs keep reproducing the frozen SNR."""
    root = _july_repo(tmp_path)
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    skybase = next(row for row in r.rows if row.prime == "skybase")
    assert skybase.dv == Decimal("37629.25") + Decimal("95303.38") + Decimal("152255.89")
    assert abs(skybase.derived_send - Decimal("374488.52")) < Decimal("0.01")


def test_historical_negative_supply_share_nets_in_send_not_mint(tmp_path):
    """Osero July: sv = −106.69 sits in the send; the mint is the Sky
    share alone."""
    root = _july_repo(tmp_path)
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    osero = next(row for row in r.rows if row.prime == "osero")
    assert osero.mint == Decimal("497")
    assert osero.derived_mint == Decimal("496.99")
    assert abs(osero.derived_send - Decimal("12042.74")) < Decimal("0.01")


def test_pin_drift_beyond_tolerance_warns(tmp_path):
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"]["2026-07"]["obex"]["mint"] = 2600000  # 64K off
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert any("obex mint: pinned" in w for w in r.warnings)


def test_unpinned_prime_uses_rounded_derivation(tmp_path):
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    del cfg["msc_preview"]["2026-07"]["osero"]["mint"]
    del cfg["msc_preview"]["2026-07"]["osero"]["send"]
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    osero = next(row for row in r.rows if row.prime == "osero")
    assert osero.mint == Decimal("497")
    assert osero.send == Decimal("12043")


def test_missing_prime_artifact_fails_loud(tmp_path):
    root = _july_repo(tmp_path)
    import shutil
    shutil.rmtree(root / "settlements" / "keel")
    with pytest.raises(FileNotFoundError, match="keel"):
        compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)


def test_render_summary_carries_headline(tmp_path):
    root = _july_repo(tmp_path)
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    md = render_summary(r)
    assert "10,517,425.81" in md
    assert "14,097,718" in md
    assert "ACCRUAL basis" in md


def test_unknown_preview_prime_raises(tmp_path):
    """A typo'd prime key must fail loud — it would otherwise silently drop
    that prime's prior-cycle corrections from a published figure."""
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"]["2026-07"]["sparkk"] = {"mint": 1, "send": 1}
    with pytest.raises(ValueError, match="unknown key"):
        compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)


def test_unknown_preview_field_raises(tmp_path):
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"]["2026-07"]["obex"]["skyadj"] = 100
    with pytest.raises(ValueError, match="unknown field"):
        compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)


def test_month_without_preview_warns(tmp_path):
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"] = {}
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert any("no entry for 2026-07" in w for w in r.warnings)


def test_non_msc_pin_freezes_the_leg_and_warns_on_drift(tmp_path):
    """The MSC pins alone don't freeze SNR — the non-MSC artifact is
    regenerated whenever its sources refresh."""
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"]["2026-07"]["non_msc"] = {
        "income": "15638940.230161597548",
        "expense": "19219232.42222744613186680462",
    }
    # Live artifact drifts by 1,000 — the pin must win, with a warning.
    _seed = root / "settlements" / "non_msc" / "2026-07" / "provenance.json"
    _seed.write_text(json.dumps({"results": {
        "total_income": "15637940.230161597548",
        "total_expense": "19219232.42222744613186680462"}, "warnings": []}))
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert r.sky_net_revenue.quantize(Decimal("0.01")) == Decimal("10517425.81")
    assert any("non_msc income: pinned" in w for w in r.warnings)


def test_dsb_rides_the_previewed_settlement(tmp_path):
    """MSC#11 announces no DSB (July = 0), but a cycle that does must
    deduct it from the MSC leg."""
    root = _july_repo(tmp_path)
    cfg = json.loads(json.dumps(_JULY_CFG))
    cfg["msc_preview"]["2026-07"]["dsb"] = 34902
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert r.msc_net == Decimal("14097718") - Decimal("34902")


def test_non_ilk_prime_with_sky_share_raises(tmp_path):
    """A prime with no allocator ilk cannot mint — a non-zero Sky share
    would vanish from both mint and send."""
    root = _july_repo(tmp_path)
    p = root / "settlements" / "keel" / "2026-07" / "provenance.json"
    d = json.loads(p.read_text())
    d["results"]["sky_revenue"] = "5000"
    d["results"]["prime_agent_revenue"] = "5000"
    p.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="no allocator ilk"):
        compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)


def test_adjustments_alone_do_not_claim_published_preview_is_reconciled(tmp_path):
    import copy
    root = _july_repo(tmp_path)
    cfg = copy.deepcopy(_JULY_CFG)
    cfg["msc_preview"]["2026-07"] = {"grove": {"sky_adj": -165013.90}}
    result = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert any("not a fully reconciled" in w for w in result.warnings)
    assert "not a fully reconciled" in render_summary(result)


@pytest.mark.parametrize('prime', ['osero', 'spark', 'grove', 'obex'])
@pytest.mark.parametrize('label,expected_send', [('2026-09', '80'), ('2026-10', '100'), ('2027-01', '100')])
def test_financed_operating_shortfall_is_not_deducted_twice(tmp_path, prime, label, expected_send):
    _seed_prime(tmp_path, prime, label, sky='50', par='30', ar='90', dr='10')
    _seed_non_msc(tmp_path, label, '0', '0')
    cfg = {'accrual_primes': [prime], 'allocator_ilks': {prime: 'x'}}
    result = compute_sky_total_accrual(Month.parse(label), repo_root=tmp_path, config=cfg)
    row, = result.rows
    assert row.sv == Decimal('-20')  # Economic loss remains visible.
    assert row.mint == Decimal('50')  # Full CoF still borrowed.
    assert row.send == Decimal(expected_send)
    assert result.sky_net_revenue == Decimal('50') - Decimal(expected_send)


@pytest.mark.parametrize('supply_adj,demand_adj,credit,expected_mint,expected_send', [
    ('0', '0', '5514', '50', '5614'),  # Refund never adds allocator debt.
    ('-7', '-3', '0', '50', '90'),   # Explicit historical debits still apply.
    ('7', '0', '0', '57', '107'),    # Historical credit not absorbed by current loss.
])
def test_shortfall_policy_preserves_explicit_adjustments(
        tmp_path, supply_adj, demand_adj, credit, expected_mint, expected_send):
    label = '2026-10'
    _seed_prime(tmp_path, 'osero', label, sky='50', par='30', ar='100')
    _seed_non_msc(tmp_path, label, '0', '0')
    cfg = {'accrual_primes': ['osero'], 'allocator_ilks': {'osero': 'x'},
           'msc_preview': {label: {'osero': {'sv_adj': supply_adj, 'dv_adj': demand_adj,
                                           'send_credit': credit}}}}
    row, = compute_sky_total_accrual(Month.parse(label), repo_root=tmp_path, config=cfg).rows
    assert row.mint == Decimal(expected_mint)
    assert row.send == Decimal(expected_send)


@pytest.mark.parametrize('has_ilk,par,expected_mint,expected_send', [
    (True, '70', '70', '120'),  # Profitable borrower keeps existing treatment.
    (False, '-20', '0', '80'), # No debt financing: signed supply still offsets demand.
])
def test_shortfall_policy_leaves_other_cashflows_unchanged(
        tmp_path, has_ilk, par, expected_mint, expected_send):
    label = '2026-10'
    _seed_prime(tmp_path, 'example', label, sky='50' if has_ilk else '0', par=par, ar='100')
    _seed_non_msc(tmp_path, label, '0', '0')
    cfg = {'accrual_primes': ['example'], 'allocator_ilks': {'example': 'x'} if has_ilk else {}}
    row, = compute_sky_total_accrual(Month.parse(label), repo_root=tmp_path, config=cfg).rows
    assert row.mint == Decimal(expected_mint)
    assert row.send == Decimal(expected_send)


def _seed_dsb(root: Path, label: str, replenishment: str) -> None:
    d = root / "settlements" / "dsb" / label
    d.mkdir(parents=True)
    (d / "provenance.json").write_text(json.dumps({"results": {
        "remaining_start": "0", "payouts": replenishment, "returns": "0",
        "net_outflows": replenishment, "remaining_end": "0",
        "replenishment": replenishment, "opening_balance": "0",
        "closing_balance": "0", "funding": "0",
    }}))


def test_dsb_replenishment_is_required_and_deducted_from_its_start_month(tmp_path):
    root = _july_repo(tmp_path)
    base = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    cfg = {**_JULY_CFG, "dsb_replenishment": {"transition_start": "2026-07",
                                              "deduct_from": "2026-07"}}
    with pytest.raises(FileNotFoundError, match="run_dsb_2026"):
        compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    _seed_dsb(root, "2026-07", "12345.6")
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert r.dsb == Decimal("12346")
    assert r.sky_net_revenue == base.sky_net_revenue - Decimal("12346")
    assert "Demand Side Buffer (Step 0)" in render_summary(r)


def test_dsb_before_its_start_month_keeps_the_published_convention(tmp_path):
    root = _july_repo(tmp_path)
    cfg = {**_JULY_CFG, "dsb_replenishment": {"transition_start": "2026-10",
                                              "deduct_from": "2026-11"}}
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    base = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=_JULY_CFG)
    assert r.dsb_report is None and render_summary(r) == render_summary(base)


def test_pinned_dsb_wins_and_warns_on_drift(tmp_path):
    root = _july_repo(tmp_path)
    _seed_dsb(root, "2026-07", "500")
    preview = {**_JULY_CFG["msc_preview"]["2026-07"], "dsb": 400}
    cfg = {**_JULY_CFG, "msc_preview": {"2026-07": preview},
           "dsb_replenishment": {"transition_start": "2026-07", "deduct_from": "2026-07"}}
    r = compute_sky_total_accrual(Month(2026, 7), repo_root=root, config=cfg)
    assert r.dsb == Decimal("400")
    assert any("scanned replenishment 500.00" in w for w in r.warnings)
