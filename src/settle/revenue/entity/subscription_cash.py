"""Unissued/cancelled Centrifuge subscription cash is a separate owned asset.

It earns no NAV yield and is not an issued-share Sky direct exposure. The
existing async valuation already includes issued shares and redemption claims;
only the two excluded deposit-cash fields are added to the balance sheet here.
"""

from decimal import Decimal

from ...normalize.async_vaults import decode_async_vault_exposure
from ...normalize.prices import par_stable_price
from ..verification import digest
from .project import combine, known


def collect(source, venue, block):
    chain = str(venue.chain)
    vault = venue.centrifuge_vault.hex
    owner = venue.holder_override or source.prime.alm[venue.chain]
    if venue.underlying is None:
        raise ValueError("Subscription cash requires an explicit underlying")
    asset = source.number(chain, vault, "asset()", block)
    share = source.number(chain, vault, "share()", block)
    manager = source.number(chain, vault, "asyncManager()", block)
    if (
        asset != int(venue.underlying.address.hex, 16)
        or share != int(venue.token.address.hex, 16)
        or not 0 < manager < 2**160
        or source.number(chain, venue.underlying.address.hex, "decimals()", block)
        != venue.underlying.decimals
    ):
        raise ValueError("Subscription manager/share/underlying scope differs from chain")
    manager = f"0x{manager:040x}"
    raw = source.call(
        chain, manager, "investments(address,address)", block, int(vault, 16), int(owner.hex, 16)
    )
    # Validate exactly the same ten-field ABI and ranges as economic ownership.
    decode_async_vault_exposure(raw, venue.token.decimals, venue.underlying.decimals)
    words = [int(raw[i : i + 64], 16) for i in range(2, len(raw), 64)]
    amount = Decimal(words[4] + words[6]) / 10**venue.underlying.decimals
    amount *= par_stable_price(venue.underlying)
    proof = dict(
        chain=chain,
        vault=vault,
        manager=manager,
        owner=owner.hex,
        share=venue.token.address.hex,
        asset=venue.underlying.address.hex,
        block=block,
        raw=raw,
        pending_assets_raw=str(words[4]),
        cancelled_assets_raw=str(words[6]),
    )
    result = known(amount, recognition="closing_balance", refs=[digest(proof)])
    result.update(
        basis="owned_unissued_and_cancelled_subscription_cash_no_NAV_yield", evidence=proof
    )
    return result


def attach(owned, fact, spec):
    if not spec.get("centrifuge_vault"):
        return owned
    pending = fact.get("subscription_cash") or known(
        reason="Unissued/cancelled subscription cash has not been independently measured",
        recognition="closing_balance",
    )
    result = combine([owned, pending])
    result["recognition"] = "closing_balance"
    result["closing_evidence"] = dict(issued_ownership=owned, subscription_cash=pending)
    return result
