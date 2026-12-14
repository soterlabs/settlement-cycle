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
