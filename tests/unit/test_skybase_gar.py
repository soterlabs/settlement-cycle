"""GAR keeps its service month after moving from MSC to direct buffer payments."""

from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from settle.revenue.entity.build import cash_rows, income_rows
from settle.revenue.entity.config import expenses, load
from settle.revenue.entity.gar import earned, receipt_period, sources
from tests.unit.test_entity_reporting import (
    OTHER,
    OWNER,
    TOKEN,
    config,
    event,
    evidence,
    find,
    income,
)
from tests.unit.test_skybase_entity import base


def test_gar_earned_months_full_year_and_ytd_do_not_follow_receipt_dates():
    c = load("skybase")
    expected = [
        "94201.65",
        "323413.20",
        "189691.75",
        "110770.74",
        "139989.00",
        "148750.75",
        "105174.26",
        "157452.96",
        "146359.47",
        "186004.12",
    ]
    total = Decimal(0)
    import calendar

    for m, value in enumerate(expected, 1):
        cutoff = date(2026, m, calendar.monthrange(2026, m)[1])
        rows, _ = income_rows(base(), cutoff, c, expenses("skybase"))
        assert find(rows, "demand.gar")["value"] == value
        total += Decimal(value)
    assert total == Decimal("1601807.90")
    # November's Sky total (MSC #15) is shipped: 1% x 20,276,624.63.
    rows, _ = income_rows(base(), date(2026, 11, 30), c, expenses("skybase"))
    assert find(rows, "demand.gar")["value"] == "202766.25"
    # December has no Sky total yet: missing, never "programme ended".
    rows, _ = income_rows(base(), date(2026, 12, 7), c, expenses("skybase"))
    cell = find(rows, "demand.gar")
    assert cell["status"] == "unavailable" and "applicability" not in cell
    assert find(rows, "statement.net_revenue")["status"] == "partial"


def test_gar_adds_to_the_published_demand_total_once_and_preserves_rounding_bridge():
    c = load("skybase")
    rows, _ = income_rows(base(), date(2026, 10, 31), c, expenses("skybase"))
    assert find(rows, "statement.net_revenue")["known_value"] == "331442.98"
    assert find(rows, "demand.gar")["period_start"] == "2026-10-01"
    assert find(rows, "demand.gar")["recognition"] == "accrual"
    # A full month-end SNR must never supply a partial-month projection.
    assert earned(date(2026, 10, 15), c)["status"] == "unavailable"
    c["gar_sources"].pop("2026-10")
    rows, _ = income_rows(base(), date(2026, 10, 31), c, expenses("skybase"))
    assert find(rows, "statement.net_revenue")["status"] == "partial"
    assert find(rows, "statement.net_revenue")["known_value"] == "145438.86"


def test_new_snr_sources_are_scoped_hashed_and_negative_months_do_not_claw_back(tmp_path):
    c = load("skybase")
    p = tmp_path / "settlements/sky_total/2026-11/summary.md"
    p.parent.mkdir(parents=True)
    p.write_text("# SKY_TOTAL — 2026-11\n\n| **Sky Net Revenue** | **123,456.78** |\n")
    got = sources(c, tmp_path)
    assert got["2026-11"]["value"] == "1234.57"
    assert len(got["2026-11"]["source_hash"]) == 64
    previous = got["2026-11"]["source_hash"]
    p.write_text("# SKY_TOTAL — 2026-11\n\n| **Sky Net Revenue** | **-123,456.78** |\n")
    assert sources(c, tmp_path)["2026-11"]["value"] == "0.00"
    assert sources(c, tmp_path)["2026-11"]["source_hash"] != previous
    p.write_text("# SKY_TOTAL — 2026-10\n\n| **Sky Net Revenue** | **123,456.78** |\n")
    with pytest.raises(ValueError, match="scope/amount"):
        sources(c, tmp_path)


def test_receipt_classification_is_recurring_but_month_matching_is_not_a_date_guess():
    c = load("skybase")
    p = c["direct_gar"]
    for received, value, month in [
        ("2026-09-18", 157453, "2026-08"),
        ("2026-10-14", 146359, "2026-09"),
        ("2026-12-03", 186004, "2026-10"),
    ]:
        e = event(1, p["payer"], p["recipient"], value * 10**18)
        e["address"] = p["token"]
        e["timestamp"] = int(datetime.fromisoformat(received).replace(tzinfo=UTC).timestamp())
        assert receipt_period(e, c) == month
        for field in ("chain", "address", "topic1", "topic2", "data"):
            bad = deepcopy(e)
            bad[field] = "base" if field == "chain" else "0x" + "0" * 64
            assert receipt_period(bad, c) is None
        e["timestamp"] = int(datetime(2026, 7, 1, tzinfo=UTC).timestamp())
        assert receipt_period(e, c) is None


def test_ambiguous_payments_remain_unclassified_and_cash_never_adds_income():
    c = {**config(), "prime": "skybase"}
    real = load("skybase")
    c["direct_gar"] = {**real["direct_gar"], "payer": OTHER, "recipient": OWNER, "token": TOKEN}
    c["gar_sources"] = real["gar_sources"]
    c["tokens"]["ethereum"][TOKEN]["decimals"] = 18
    e = event(1, OTHER, OWNER, 186004 * 10**18)
    e["timestamp"] = int(datetime(2026, 12, 3, tzinfo=UTC).timestamp())
    data = evidence(c, [e])
    data["cutoff"] = "2026-12-31"
    rows, events, _ = cash_rows(data, income(), c, {"records": []})
    assert events[0]["earned_period"] == "2026-10"
    assert events[0]["date"] == "2026-12-03"
    assert find(rows, "net-income")["value"] == "75"
    assert find(rows, "sky-demand-receipts")["value"] == "186004"
    # An explicitly reviewed capital receipt outranks an automatic amount match.
    capital = {
        "records": [
            {
                "Tx hash": e["tx_hash"],
                "Log index": "1",
                "Receiving wallet": OWNER,
                "USDS": "186004",
                "Kind": "other",
                "reporting_classification": "contributed_capital",
            }
        ]
    }
    _, events, _ = cash_rows(data, income(), c, capital)
    assert events[0]["line_id"] == "sky-contributions"
    assert "earned_period" not in events[0]
    c["gar_sources"] = deepcopy(c["gar_sources"])
    c["gar_sources"]["2026-09"]["cash_rounded"] = "186004"
    _, events, _ = cash_rows(data, income(), c, {"records": []})
    assert events[0]["line_id"] == "unclassified"


def test_msc_cutoff_is_unchanged_and_other_primes_do_not_acquire_gar():
    c = load("skybase")
    assert c["gar_rules"]["until"] == "2026-08"
    for prime in ("grove", "keel", "osero"):
        assert "direct_gar" not in load(prime)
