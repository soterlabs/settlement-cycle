from copy import deepcopy
from decimal import Decimal as D

import pytest

from settle.revenue import margin_balances as model
from settle.revenue import margin_history as history


def vat(amount):
    return "0x" + f"{amount * 10**18:064x}{10**27:064x}" + "0" * 192


def sample(prime, day, value=1):
    return dict(
        prime=prime,
        date=day,
        sky_direct="0",
        evidence_hash="e" * 64,
        **{f: {k: str(value) for k in keys} for f, keys in history.perimeter(prime).items()},
    )


@pytest.mark.parametrize("prime", history.PRIMES)
def test_complete_daily_series(prime):
    rows = [sample(prime, d, i + 1) for i, d in enumerate(model.days("2026-10"))]
    doc = history.build(prime, "2026-10", rows)
    assert D(doc["average_allocated_assets"]) == 16 * len(rows[0]["assets"])
    assert D(doc["average_funding"]) == 16 * len(rows[0]["funding"])
    assert D(doc["average_all_funding"]) - D(doc["average_funding"]) == (
        48 if prime == "spark" else 0
    )
    assert model.validate(doc) == doc
    bad = deepcopy(doc)
    bad["average_allocated_assets"] = "0"
    with pytest.raises(ValueError):
        model.validate(bad)
    with pytest.raises(ValueError):
        history.build(prime, "2026-10", rows[:-1])
    rows[0]["assets"].popitem()
    with pytest.raises(ValueError):
        history.build(prime, "2026-10", rows)


def test_grove_gross_debt_sky_ownership_and_warehouse():
    keys = history.perimeter("grove")["assets"]
    # Venues launched after the supported window (E46 Plasma, 2026-12-01)
    # stay out of the historical perimeter.
    assert "E46" not in keys
    source = dict(
        prime="grove",
        date="2026-09-30",
        views=None,
        legacy=[dict(venue_id=k, value_eom="10") for k in keys],
    )
    raw = dict(source=source, vat=[vat(1000), vat(200)], extra={"pau_ausd": "3"})
    row = history.derive(raw)
    assert row["assets"]["E42"] == "375250001"
    assert row["assets"]["E14"] == "13"
    assert "E36" not in keys and "E15" not in keys
    assert row["assets"]["E9"] == row["assets"]["E10"] == "0"
    assert row["sky_direct"] == "20"
    assert row["funding"] == {"sky_debt": "1200"}
    raw["vat"].pop()
    with pytest.raises(ValueError):
        history.derive(raw)


def test_osero_base_vault_not_in_legacy_source():
    source = dict(
        prime="osero",
        date="2026-11-26",
        views=[
            dict(enabled=True, status="available", venue_id=k, position_value_usd="10")
            for k in ("O1", "O3")
        ],
    )
    raw = dict(source=source, vat=[vat(1)], extra={})
    assert history.derive(raw)["assets"]["O4"] == "0"
    source["date"] = "2026-11-27"
    with pytest.raises(KeyError):
        history.derive(raw)
    raw["extra"]["O4"] = "123"
    assert history.derive(raw)["assets"]["O4"] == "123"


def test_revalidate_obex_evidence():
    days = model.days("2026-11")
    evidence = {
        day: dict(
            source=dict(
                prime="obex", date=day, views=None, legacy=[dict(venue_id="V1", value_eom="50")]
            ),
            vat=[vat(45)],
            extra={},
        )
        for day in days
    }
    doc = history.build("obex", "2026-11", [history.derive(v) for v in evidence.values()])
    model.validate_evidence(doc, evidence)
    evidence[days[0]]["vat"] = [vat(40)]
    with pytest.raises(ValueError):
        model.validate_evidence(doc, evidence)


def test_partial_is_not_an_observed_zero():
    with pytest.raises(ValueError, match="Incomplete daily"):
        history.positions(
            {"views": [dict(enabled=True, status="partial", venue_id="V1", position_value_usd="0")]}
        )


def test_pinned_read_does_not_depend_on_future_venue_configuration(monkeypatch):
    rows = [sample("obex", d) for d in model.days("2026-09")]
    doc = history.build("obex", "2026-09", rows)
    monkeypatch.setattr(
        history,
        "perimeter",
        lambda prime: {"assets": ["V1", "V2"], "funding": ["sky_debt"], "satellite": []},
    )
    assert model.validate(doc) == doc
    with pytest.raises(ValueError, match="scope differs"):
        model.publish(None, doc, "code", {})


def test_publication_locks_before_schema_setup(monkeypatch):
    from unittest.mock import Mock

    conn = Mock()
    monkeypatch.setattr(model, "validate_evidence", lambda *_: None)
    for prime in ("obex", "osero"):
        rows = [sample(prime, d) for d in model.days("2026-09")]
        doc = history.build(prime, "2026-09", rows)
        conn.reset_mock()
        model.publish(conn, doc, "code", {day: {} for day in model.days("2026-09")})
        first, second = conn.execute.call_args_list[:2]
        assert (
            "pg_advisory_xact_lock(hashtext('reporting_margin_balances:publish'))" in first.args[0]
        )
        assert second.args[0] == model.DDL


def test_upgrade_only_appends_to_expected_legacy_revision():
    from settle.revenue.margin_history_job import should_capture

    legacy = dict(revision_id="old", document=dict(schema_version=model.POLICY))
    assert should_capture(None, None)
    assert not should_capture(legacy, None)
    assert should_capture(legacy, "old")
    with pytest.raises(ValueError):
        should_capture(legacy, "changed")
    with pytest.raises(ValueError):
        should_capture(dict(revision_id="new", document=dict(schema_version=history.POLICY)), "new")


@pytest.mark.parametrize("prime", history.PRIMES)
def test_net_debt_retains_savings_and_excludes_satellites(prime):
    from settle.revenue.margins import net_funding

    rows = [sample(prime, d, 100) for d in model.days("2026-09")]
    for row in rows:
        row["sky_direct"] = "25" if prime in ("spark", "grove") else "0"
    doc = history.build(prime, "2026-09", rows)
    assert D(net_funding(doc)["value"]) == {"spark": 675, "grove": 75}.get(prime, 100)
    with pytest.raises(ValueError):
        net_funding({**doc, "average_sky_direct": "101"})


def test_net_spread_is_distinct_from_cost_on_assets():
    from settle.revenue.margins import POLICY, decode, project
    from settle.revenue.reporting_expenses import snapshot
    from tests.unit.test_reporting_margins import statement

    rows = [sample("spark", d, 100) for d in model.days("2026-09")]
    for row in rows:
        row["sky_direct"] = "25"
    balances = [None] * 12
    balances[8] = dict(revision_id="a" * 64, document=history.build("spark", "2026-09", rows))
    s = statement()
    leaves = ["funding.savings.venue." + k for k in rows[0]["funding"] if k != "sky_debt"]
    leaves.append("funding.savings.venue.scope.usdc")
    s["lines"].append(dict(id="funding.savings", components=[dict(id=k) for k in leaves]))
    result = project(s, [None] * 12, snapshot("spark", 2026), balances)
    assert decode(result["selection"], "spark", 2026)["policy"] == POLICY
    m = result["months"][8]
    assert D(m["denominators"]["average_funding"]["value"]) == 675
    assert D(m["denominators"]["average_gross_funding"]["value"]) == 700
    assert D(m["denominators"]["average_sky_direct"]["value"]) == 25
    rates = m["metrics"]
    assert abs(D(rates["funding_rate"]["value"]) - D(300) / 675) < D("1e-25")
    assert abs(
        D(rates["nis"]["value"]) - (D(rates["allocation_yield"]["value"]) - D(300) / 675)
    ) < D("1e-25")
    s["lines"][-1]["components"].append(dict(id="funding.savings.venue.new"))
    with pytest.raises(ValueError, match="perimeters"):
        project(s, [None] * 12, snapshot("spark", 2026), balances)
