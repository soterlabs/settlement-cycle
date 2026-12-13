"""Spark D-250. Value controlled collateral once, separately from wallet SKY and rewards."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

OWNER = int("8a3c66b30e2bbe5c2b1cff1054d869171fb87766", 16)
ENGINE = "0xce01c90de7fd1bcfa39e237fe6d8d9f569e8a6a3"
ILK = int.from_bytes(b"LSEV2-SKY-A".ljust(32, b"\0"), "big")


def attach(document):
    """Reviewed historical reads only. Never extrapolate a month-end balance or mark."""
    from .balance_sheet_sources import VAT

    cutoff = date.fromisoformat(document["cutoff"])
    proof = json.loads(Path(__file__).with_suffix(".json").read_text()).get(str(cutoff)[:7])
    if not proof or datetime.fromtimestamp(proof["open_ms"] / 1000, UTC).date() != cutoff:
        return
    if document["pins"]["ethereum"]["block"] != proof["block"]:
        raise ValueError("Staked SKY block mismatch")
    calls = {}
    # Replay the same encoded calls offline. A missing call must never hit RPC.
    for read in proof["reads"]:
        calls[read["chain"], read["contract"], read["data"]] = read["result"]

    def get(contract, sig, *args):
        from ..extract._keccak import keccak256

        data = "0x" + keccak256(sig.encode()).hex()[:8] + "".join(f"{a:064x}" for a in args)
        return calls["ethereum", contract, data]

    count = int(get(ENGINE, "ownerUrnsCount(address)", OWNER), 16)
    ilk = int(get(ENGINE, "ilk()"), 16)
    if count != 1 or ilk != ILK:
        raise ValueError("Review changed Spark staking vaults")
    urn = int(get(ENGINE, "ownerUrns(address,uint256)", OWNER, 0), 16)
    state = get(VAT, "urns(bytes32,address)", ilk, urn)
    if not urn or len(state) != 130 or int(state[66:], 16):
        raise ValueError("Review Spark staking debt")
    units = Decimal(int(state[2:66], 16)) / 10**18
    price = Decimal(proof["price"])
    if units != Decimal(proof["ink"]) or price <= 0:
        raise ValueError("Invalid staked SKY evidence")
    start = len(document["reads"])
    document["reads"].extend(proof["reads"])
    document["extra_assets"]["staked_sky"] = dict(
        status="available",
        quality="estimate",
        value=str(units * price),
        units=str(units),
        price=str(price),
        basis="Vat.urns ink x Binance SKYUSDT 23:59 UTC one-minute close, USDT at par",
        read_indices=list(range(start, len(document["reads"]))),
    )
    # D-203, D-007. Direct wallet holdings only. No ETH savings liability,
    # user reward inventory (OP/AVAX), staking collateral or receipt-token units.
    wallet = proof["wallets"]
    age = proof["open_ms"] // 1000 + 60 - wallet["updated"]
    if not 0 < age <= 7200 or min(int(wallet[k]) for k in ("rate", "eth")) <= 0:
        raise ValueError("Invalid stETH conversion or stale Chainlink ETH price")
    wst = (Decimal(wallet["safe_wst"]) + Decimal(wallet["reward_wst"])) / 10**18
    wst_price = Decimal(wallet["rate"]) * Decimal(wallet["eth"]) / 10**26
    for name, quantity, mark, basis in [
        (
            "devco_sky",
            Decimal(wallet["dev_sky"]) / 10**18,
            price,
            "DevCo SKY at Binance SKYUSDT close",
        ),
        (
            "controlled_wsteth",
            wst,
            wst_price,
            "DevCo Contractor and SparkLend Rewards wstETH at stEthPerToken x Chainlink ETH/USD",
        ),
    ]:
        document["extra_assets"][name] = dict(
            status="available",
            quality="estimate",
            value=str(quantity * mark),
            units=str(quantity),
            price=str(mark),
            basis=basis,
            block=proof["block"],
        )

    # Unwrapped reserve proceeds at Ops. The reserve bridge tracks spTokens
    # and direct WETH only. Never count either here.
    positions = proof["ops"]["assets"]
    if set(positions) != {"WBTC", "LBTC", "rETH", "ezETH"}:
        raise ValueError("Unexpected Ops underlying coverage")
    value = Decimal(0)
    for symbol, (raw, quote) in positions.items():
        if int(raw) < 0 or (int(raw) and int(quote) <= 0):
            raise ValueError("Unpriced Ops underlying")
        decimals = 8 if symbol in {"WBTC", "LBTC"} else 18
        value += Decimal(raw) * Decimal(quote) / 10 ** (decimals + 8)
    document["extra_assets"]["ops_underlyings"] = dict(
        status="available",
        quality="estimate",
        value=str(value),
        block=proof["block"],
        oracle=proof["ops"]["oracle"],
        basis="Ops spot WBTC, LBTC, rETH and ezETH at closing SparkLend oracle",
    )
