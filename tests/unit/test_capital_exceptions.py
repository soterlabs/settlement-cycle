"""Capital exceptions: non-principal outflows kept out of a venue's notional."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from settle.domain.config import load_prime_by_id
from settle.load.capital_exceptions import apply_capital_exceptions, load_capital_exceptions
from settle.load.summary import render_summary

_ENTRY = """\
2026-11:
  grove:
    - id: x
      venue: E42
      date: '2026-11-28'
      amount: '5250000'
      counterparty: '0x3E23311f9FF660E3c3d87E4b7c207b3c3D7e04f0'
      txs: ['0xAB']
      reason: not principal
      approved_by: operator
      approved_on: '2026-12-09'
"""


def _prov(month="2026-11"):
    return {
        "prime_id": "grove", "month": month,
        "period": {"start": f"{month}-01", "end": f"{month}-30", "n_days": 30},
        "results": {"sky_revenue": "0", "sde_revenue": "0", "prime_agent_revenue": "0", "agent_rate": "0",
                    "distribution_rewards": "0", "gar": "0", "chronicle_points": "0"},
        "dr_breakdown": [], "venue_breakdown": [{"venue_id": "E42"}],
    }


def test_loader_normalizes_and_validates(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text(_ENTRY)
    [e] = load_capital_exceptions("2026-11", "grove", path=path)
    assert e["amount"] == "5250000" and e["counterparty"].startswith("0x3e23311f") and e["txs"] == ["0xab"]
    assert load_capital_exceptions("2026-10", "grove", path=path) == []
    path.write_text(_ENTRY.replace("'2026-11-28'", "'2026-10-28'"))
    with pytest.raises(ValueError, match="outside its month"):
        load_capital_exceptions("2026-11", "grove", path=path)
    path.write_text(_ENTRY.replace("'5250000'", "'-1'"))
    with pytest.raises(ValueError, match="invalid"):
        load_capital_exceptions("2026-11", "grove", path=path)
    path.write_text(_ENTRY.replace("      approved_by: operator\n", ""))
    with pytest.raises(ValueError, match="fields"):
        load_capital_exceptions("2026-11", "grove", path=path)


def test_grove_november_exception_is_rendered_and_changes_no_figure():
    prov = _prov()
    before = dict(prov["results"])
    apply_capital_exceptions(prov)
    [e] = prov["capital_exceptions"]
    assert (e["venue"], e["date"], e["amount"]) == ("E42", "2026-11-28", "5250000")
    assert prov["results"] == before
    out = render_summary(prov)
    assert "## Capital exceptions" in out and "$5,250,000.00" in out and "base rate" in out


def test_no_exception_section_without_entries():
    prov = _prov("2026-10")
    apply_capital_exceptions(prov)
    assert "capital_exceptions" not in prov and "Capital exceptions" not in render_summary(prov)


def test_unknown_venue_is_rejected(monkeypatch, tmp_path):
    import settle.load.capital_exceptions as ce
    path = tmp_path / "x.yaml"
    path.write_text(_ENTRY.replace("venue: E42", "venue: E999"))
    real = ce.load_capital_exceptions
    monkeypatch.setattr(ce, "load_capital_exceptions", lambda m, p: real(m, p, path=path))
    with pytest.raises(ValueError, match="unknown venue"):
        apply_capital_exceptions(_prov())


def test_e42_notional_includes_november_principal_but_not_the_exception():
    e42 = next(v for v in load_prime_by_id("grove").venues if v.id == "E42")
    sched = {s.start_date: s.amount for s in e42.notional_principal_usd}
    assert sched[date(2026, 11, 12)] == Decimal("408500001")
    assert max(sched) == date(2026, 11, 12)


def test_direction_is_optional_and_validated(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text(_ENTRY)
    assert "direction" not in load_capital_exceptions("2026-11", "grove", path=path)[0]
    path.write_text(_ENTRY.replace("      venue: E42\n", "      venue: E42\n      direction: inflow\n"))
    assert load_capital_exceptions("2026-11", "grove", path=path)[0]["direction"] == "inflow"
    path.write_text(_ENTRY.replace("      venue: E42\n", "      venue: E42\n      direction: sideways\n"))
    with pytest.raises(ValueError, match="direction"):
        load_capital_exceptions("2026-11", "grove", path=path)


def test_grove_december_return_is_an_inflow_and_rendered_as_return():
    prov = _prov("2026-12")
    apply_capital_exceptions(prov)
    (entry,) = prov["capital_exceptions"]
    assert entry["direction"] == "inflow" and entry["amount"] == "5250000"
    assert entry["counterparty"] == "0x69e1447d669f326cf2aa68e2c48c3514bb87234d"
    out = render_summary(prov)
    assert "Return: USDC returned" in out and "neither venue principal nor income" in out


def test_november_rendering_is_unchanged_by_the_direction_option():
    prov = _prov()
    apply_capital_exceptions(prov)
    out = render_summary(prov)
    assert "Return:" not in out and "neither venue principal nor income" not in out
