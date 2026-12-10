"""Original award and trading volumes determine expense, not reference figures."""

import json
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal as D
from importlib.resources import files

import pytest

from settle.revenue.expense_inputs import contributor_input
from settle.revenue.native_contributor import interval, monthly, normalize, terms


def source():
    return json.loads(files("settle.revenue").joinpath("contributor_compensation.json").read_text())


def test_primary_input_has_no_monthly_targets_and_matches_original_award_and_market():
    raw = source()
    assert "months" not in raw and "schedule" not in raw
    grant = terms(raw)
    assert grant["tokens"] == D(1200000000)
    assert grant["price"] == D(".063907")
    assert grant["end"] - grant["start"] == 1460 * 86400
    a, ref = contributor_input()
    replay, again = contributor_input(ref)
    assert replay == a and again == ref
    assert D(a["months"]["2026-01"]) != D(a["months"]["2026-02"])
    assert abs(D(a["months"]["2026-01"]) / 31 - D(a["months"]["2026-02"]) / 28) < D(".001")


def test_claimed_amount_does_not_change_service_expense_and_native_targets_are_rejected():
    raw = source()
    changed = deepcopy(raw)
    changed["award_read"]["result"] = changed["award_read"]["result"][:-64] + "0" * 64
    assert normalize(raw)["months"] == normalize(changed)["months"]
    raw["months"] = {"2026-01": "999999999"}
    with pytest.raises(ValueError, match="monthly targets"):
        normalize(raw)


def test_expense_clamps_to_service_period_and_uses_actual_completed_days_for_mtd():
    raw = source()
    assert interval(raw, datetime(2025, 1, 1, tzinfo=UTC), datetime(2025, 6, 1, tzinfo=UTC)) == 0
    assert interval(raw, datetime(2030, 1, 1, tzinfo=UTC), datetime(2030, 2, 1, tzinfo=UTC)) == 0
    full = D(monthly(raw, "2026-02"))
    partial = D(monthly(raw, "2026-02", date(2026, 2, 10)))
    assert abs(partial - full * 10 / 28) < D(".01")
    grant = terms(raw)
    at_start = datetime.fromtimestamp(grant["start"], UTC)
    at_end = datetime.fromtimestamp(grant["end"], UTC)
    assert interval(raw, at_start, at_end) == grant["tokens"] * grant["price"]


@pytest.mark.parametrize("bad", ["contract", "token", "recipient", "price"])
def test_wrong_award_or_price_evidence_is_not_a_valid_contributor_cost(bad):
    raw = source()
    if bad == "contract":
        raw["award_read"]["contract"] = "0x" + "0" * 40
    elif bad == "token":
        raw["award_read"]["gem_result"] = "0x" + "0" * 64
    elif bad == "recipient":
        raw["award_read"]["result"] = "0x" + "0" * 64 + raw["award_read"]["result"][66:]
    else:
        raw["grant_price_evidence"]["candle"][5] = "0"
    with pytest.raises(ValueError):
        normalize(raw)
