"""Pinned reporting debt for legacy allocator tests outside MSC configuration."""

from decimal import Decimal, localcontext

from ...domain.primes import Address, Chain
from ...extract import rpc
from ..verification import digest
from .project import known


def collect(config, evidence):
    rule = config["debt_measurement"]
    block = evidence["chains"]["ethereum"]["pins"]["closing"]["block"]
    if rule["method"] != "vat_urn_art_times_ilk_rate":
        raise ValueError("Unreviewed reporting debt method")
    vat = Address.from_str(rule["vat"])
    ilk = rule["ilk_bytes32"][2:]
    vault = Address.from_str(rule["vault"])
    if len(ilk) != 64:
        raise ValueError("Invalid reporting debt ilk")
    urn = rpc.eth_call(Chain.ETHEREUM, vat, "0x2424be5c" + ilk + vault.hex[2:].zfill(64), block)
    ilks = rpc.eth_call(Chain.ETHEREUM, vat, "0xd9638d36" + ilk, block)
    if len(urn) != 130 or len(ilks) != 322:
        raise ValueError("Malformed reporting debt state")
    art, rate = int(urn[66:130], 16), int(ilks[66:130], 16)
    if art and not rate:
        raise ValueError("Nonzero reporting urn debt without a rate")
    with localcontext() as context:
        context.prec = 100
        amount = Decimal(art) * rate / 10**45
    proof = dict(rule=rule, block=block, urn=urn, ilks=ilks)
    cell = known(amount, recognition="closing_balance", refs=[digest(proof)])
    cell["evidence"] = proof
    return cell
