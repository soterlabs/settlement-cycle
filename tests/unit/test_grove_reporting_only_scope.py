"""Robinhood and Plasma are tracked for Grove from December, never settled."""

from datetime import date

from settle.domain import Chain
from settle.domain.config import load_prime_by_id


def test_new_venues_are_reporting_only_and_dated():
    grove = load_prime_by_id("grove")
    venues = {v.id: v for v in grove.venues if v.id in {"E39", "E45", "E46"}}
    assert set(venues) == {"E39", "E45", "E46"}
    for v in venues.values():
        assert not v.settles and v.reporting_view.enabled
        assert v.start_date == date(2026, 12, 1)
    assert venues["E45"].cash_distributions[0].payer.hex == "0x5b01773138f17b38d1987558e576fa193db71a00"


def test_closed_months_keep_their_chain_set():
    grove = load_prime_by_id("grove")
    assert Chain.ROBINHOOD not in grove.chains_at(date(2026, 11, 30))
    assert Chain.PLASMA not in grove.chains_at(date(2026, 11, 30))
    assert {Chain.ROBINHOOD, Chain.PLASMA} <= grove.chains_at(date(2026, 12, 31))


def test_plasma_chain_is_wired():
    from settle.extract.rpc import RPC_ENV_VARS
    from settle.revenue.cash_flow.collector import RPC_KEYS
    from settle.normalize.prices import is_par_stable
    from settle.domain.primes import Token, Address
    from settle.extract.hypersync import HYPERSYNC_HOSTS
    assert HYPERSYNC_HOSTS["plasma"] == "plasma.hypersync.xyz"
    assert RPC_ENV_VARS[Chain.PLASMA] == RPC_KEYS["plasma"] == "PLASMA_RPC"
    usdt0 = Token(chain=Chain.PLASMA, address=Address.from_str("0xb8ce59fc3717ada4c02eadf9682a9e934f625ebb"),
                  symbol="USDT0", decimals=6)
    assert is_par_stable(usdt0)
