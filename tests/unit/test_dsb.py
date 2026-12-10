"""Demand Side Buffer replenishment: classification, reconciliation, transition."""

from __future__ import annotations

from decimal import Decimal as D
from pathlib import Path

import pytest

from settle.compute.dsb import compute_dsb_monthly, load_dsb_monthly, write_dsb
from settle.normalize.sources.hypersync_dsb import DsbMonthFlows, DsbTransfer

DSB = "0x5e2fec3a3c4e63a422e45c1bb83edb3a5ad0543b"
MERKL = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
ZERO = "0x" + "0" * 40


def _t(sender, recipient, amount, i=0):
    return DsbTransfer(block_number=1 + i, block_time=1_800_000_000 + i, transaction_hash=f"0x{i:064x}",
                       log_index=i, sender=sender, recipient=recipient, amount=D(amount))


def _flows(opening, closing, *transfers):
    return DsbMonthFlows(month="2026-11", dsb=DSB, from_block=1, to_block=99,
                         opening_balance=D(opening), closing_balance=D(closing),
                         transfers=tuple(transfers))


def _november():
    # The real November 2026 movements: 1M top-up minted by the MSC#14 spell,
    # 98,068.92 reclaimed from the Merkl distributor, 149,115 paid out.
    return _flows("245320.34", "1194274.26",
                  _t(DSB, MERKL, "128674", 0), _t(DSB, "0x" + "6" * 40, "16400", 1),
                  _t(DSB, "0x" + "a" * 40, "2715", 2), _t(DSB, "0x" + "e" * 40, "1326", 3),
                  _t(ZERO, DSB, "1000000", 4), _t(MERKL, DSB, "98068.92", 5))


def test_top_ups_are_excluded_and_returns_are_netted():
    r = compute_dsb_monthly(_november(), remaining_start=D("245320.34"))
    assert (r.payouts, r.returns, r.funding) == (D("149115"), D("98068.92"), D("1000000"))
    assert r.net_outflows == D("51046.08")
    assert r.remaining_end == D("194274.26")
    assert r.replenishment == 0


def test_replenishment_starts_only_when_the_opening_balance_runs_out():
    flows = _flows("1000", "700", _t(DSB, MERKL, "300"))
    partial = compute_dsb_monthly(flows, remaining_start=D("120"))
    assert (partial.replenishment, partial.remaining_end) == (D("180"), 0)
    exhausted = compute_dsb_monthly(flows, remaining_start=D("0"))
    assert (exhausted.replenishment, exhausted.remaining_end) == (D("300"), 0)


def test_net_returns_carry_forward_instead_of_a_negative_expense():
    r = compute_dsb_monthly(_flows("0", "50", _t(MERKL, DSB, "50")), remaining_start=D("0"))
    assert (r.net_outflows, r.replenishment, r.remaining_end) == (D("-50"), 0, D("50"))


def test_unreconciled_balance_fails_closed():
    with pytest.raises(ValueError, match="closing balance"):
        compute_dsb_monthly(_flows("100", "90", _t(DSB, MERKL, "5")), remaining_start=D("0"))


def test_artifact_round_trip_and_missing_report(tmp_path: Path):
    r = compute_dsb_monthly(_november(), remaining_start=D("245320.34"))
    write_dsb(r, tmp_path / "settlements" / "dsb" / "2026-11")
    loaded = load_dsb_monthly(tmp_path, "2026-11")
    assert loaded["replenishment"] == 0 and loaded["net_outflows"] == D("51046.08")
    assert "Net DSB outflows** | **51,046.08" in (tmp_path / "settlements/dsb/2026-11/summary.md").read_text()
    with pytest.raises(FileNotFoundError, match="run_dsb_2026"):
        load_dsb_monthly(tmp_path, "2026-12")
