"""Unissued deposits are assets at cost; issued-share SDE/yield are disjoint."""

from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from settle.domain.config import load_prime_by_id
from settle.revenue.entity.project import known
from settle.revenue.entity.subscription_cash import attach, collect


def fixture():
    prime = load_prime_by_id("grove")
    venue = next(v for v in prime.venues if v.id == "E9")
    words = [100, 17, 10**18, 0, 25 * 10**6, 9, 3 * 10**6, 2, 0, 0]
    reads = {
        "asset()": int(venue.underlying.address.hex, 16),
        "share()": int(venue.token.address.hex, 16),
        "asyncManager()": 123,
        "decimals()": venue.underlying.decimals,
    }
    source = NS(
        prime=prime,
        number=lambda c, a, sig, b: reads[sig],
        call=lambda *args: "0x" + "".join(f"{w:064x}" for w in words),
    )
    return source, venue, words, reads


def test_subscription_cash_uses_only_unissued_and_cancelled_assets_without_nav():
    source, venue, _words, _reads = fixture()
    pending = collect(source, venue, 20)
    assert D(pending["value"]) == 28
    assert pending["evidence"]["pending_assets_raw"] == str(25 * 10**6)
    assert pending["evidence"]["cancelled_assets_raw"] == str(3 * 10**6)
    owned = known("0", recognition="closing_balance")
    combined = attach(owned, dict(subscription_cash=pending), dict(centrifuge_vault="configured"))
    assert D(combined["value"]) == 28
    assert owned["value"] == "0"


@pytest.mark.parametrize("broken", ["share", "asset", "manager", "flag", "range"])
def test_no_guessed_zero_on_wrong_contract_or_malformed_manager_state(broken):
    source, venue, words, reads = fixture()
    if broken in {"share", "asset"}:
        reads[broken + "()"] = 1
    elif broken == "manager":
        reads["asyncManager()"] = 0
    elif broken == "flag":
        words[8] = 2
    else:
        words[4] = 2**128
    with pytest.raises(ValueError):
        collect(source, venue, 20)


def test_missing_pending_deposit_read_is_not_zero_even_with_known_issued_ownership():
    cell = attach(known("0"), {}, dict(centrifuge_vault="configured"))
    assert cell["status"] == "partial" and cell["value"] is None
    assert cell["known_value"] == "0"


def test_subscription_cash_is_not_removed_as_part_of_sky_issued_shares(monkeypatch):
    from settle.revenue.entity.ownership import closing
    from tests.unit.test_native_closing_ownership import fixture as ownership_fixture

    config, native = ownership_fixture(monkeypatch)
    config["venues"][0]["centrifuge_vault"] = "configured"
    native["positions"]["F"]["subscription_cash"] = known("25", recognition="closing_balance")
    stocks, sky = closing(config, native, date(2026, 1, 31))
    assert stocks["F"]["value"] == "25"
    assert sky["value"] == "525"  # Fixed 200 + capped 325; no unissued 25 deduction.
