"""Recognize owned Grove pool cash and previously reviewed issuer settlements."""

from collections import defaultdict
from decimal import Decimal

from ...compute import grove_agora_redemptions as agora
from ...compute import grove_apollo_cash_settlements as apollo
from ...compute import grove_galaxy_arch_capital as galaxy
from ...extract._keccak import keccak256
from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize.allocation_curve_swaps import EXCHANGE

AUSD, USDC = agora.AUSD, agora.USDC
AUSD_EXCHANGE = "0xa19d9d64ece53a3a85e2c30725d31d09bec157a9"


def event_topic(signature):
    return "0x" + keccak256(signature.encode()).hex()


MINT = event_topic("Mint(address,address,int24,int24,uint128,uint256,uint256)")
COLLECT = event_topic("Collect(address,address,int24,int24,uint128,uint128)")
SWAP = event_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
POOL_TOPICS = {MINT, COLLECT, SWAP, EXCHANGE}
ISSUER_PAYOUTS = {
    tx: (block, amount, "Apollo ACRDX redemption")
    for payments, _, _ in apollo.GROUPS
    for tx, block, amount in payments
}
ISSUER_PAYOUTS.update(
    {tx: (block, -amount, "Galaxy ARCH principal cash") for tx, block, amount in galaxy.FLOWS}
)
ISSUER_PAYOUTS.update(
    {
        tx: (block, amount, "Agora AUSD redemption")
        for _, payments, _ in agora.GROUPS
        for tx, block, amount in payments
    }
)
ISSUER_PAYOUTS.update(
    {
        tx: (block, -amount, "Agora AUSD subscription")
        for payments, _, _ in agora.SUBSCRIPTIONS
        for tx, block, amount in payments
    }
)

# The November 19, 2026 Grove proxy spell (executed November 23) rotated the
# Agora AUSD mint and redeem addresses; Atlas A.6.1.1.2.2.6.1.3.1.11.1.2.2.5.
# The issuer delivers AUSD and pays redemptions from the two addresses
# observed against them on chain. Reporting only: the settlement compute
# modules keep their reviewed pre-rotation groups unchanged.
AGORA_MINT_2026_11 = "0xc6a7d3662e7d38f8e3a1e991116f6c3628bd7edf"
AGORA_REDEEM_2026_11 = "0x9307672c95c7b92e659da63ef5ee64b0c0d14619"
AGORA_DELIVERER_2026_11 = "0x080f646713bce0da8c08770d407818de47639cf5"
AGORA_PAYER_2026_11 = "0x651ce69295f1bc81f93d70efaa3294977b964c62"
AGORA_CASH_PEERS = {agora.WALLET, AGORA_MINT_2026_11, AGORA_PAYER_2026_11}

# Reviewed reporting-only issuer cash outside the settlement modules' groups.
# Each entry is pinned to its block and exact USDC amount.
REPORTING_ISSUER_PAYOUTS = {
    # Coinbase Prime 1 (0xcd531ae9), the reviewed Apollo ACRDX redemption
    # payer (docs/grove/apollo-cash-settlements-2026-10-08.md): a $1 test,
    # then the proceeds of the 5,238,612.56 ACRDX shares burned on Plume in
    # 0xff8be22d1bd2193e52d446a52d0a3cdc311847fefa552570f9100a594b384a13.
    "0xe941e13e307d340da5dd06402a8593e507d175d018578db459991b3806e02c44": (
        26399149, Decimal("1"), "Apollo ACRDX redemption",
    ),
    "0xaae6374a59f3ffd6a4a811572250e96a6576d4336bcbf034ddf20ee81396529f": (
        26399638, Decimal("5365944.37"), "Apollo ACRDX redemption",
    ),
    # Sent 2026-11-30 23:59:59 UTC; the exact 1,230,727.060456 AUSD arrived
    # from the issuer at 2026-12-01 00:40 in
    # 0x01fc136fc305ff45cb5c21616faf51fd651ddee9a33f9bb1465f9afd47b1140f
    # (block 26531744), after the month's transaction scan closes.
    "0x9910feaa5bc3e335dd1dd3227300953c449b7bf67a1460fcafa0991c02a50e19": (
        26531541, Decimal("-1230727.060456"), "Agora AUSD subscription",
    ),
}
if set(REPORTING_ISSUER_PAYOUTS) & set(ISSUER_PAYOUTS):
    raise ValueError("Reporting issuer payout duplicates a reviewed settlement group")
ISSUER_PAYOUTS.update(REPORTING_ISSUER_PAYOUTS)


def pool_contracts(config):
    return {
        venue["token"]["address"].lower(): venue.get("nft_position_manager", "").lower()
        for venue in config["venues"]
        if venue["id"] in {"E11", "E12"}
    }


def relevant_log(log, pools):
    topic = log["topics"][0]
    return (log["address"] in pools and topic in POOL_TOPICS) or (
        log["address"] == AUSD and topic == TRANSFER_TOPIC0 and len(log["topics"]) == 3
    )


def address(word):
    return f"0x{word & ((1 << 160) - 1):040x}"


def amount_words(data):
    return (
        [int(data[i : i + 64], 16) for i in range(2, len(data), 64)] if len(data) % 64 == 2 else []
    )


def signed(word):
    return word - 2**256 if word >= 2**255 else word


def ausd_leg(logs, sender, receiver, amount=None):
    return any(
        log["address"] == AUSD
        and log["topics"]
        == [TRANSFER_TOPIC0, "0x" + sender[2:].zfill(64), "0x" + receiver[2:].zfill(64)]
        and (int(log["data"], 16) > 0 if amount is None else int(log["data"], 16) == amount)
        for log in logs
    )


def pool_event(log, peer, wallet, manager, cash, logs):
    if log["address"] != peer:
        return False
    topic, *indexed = log["topics"]
    words = amount_words(log["data"])
    if topic == MINT and len(indexed) == 3 and len(words) == 4:
        return cash < 0 and indexed[0][-40:] == manager[2:] and words[3] == -cash
    if topic == COLLECT and len(indexed) == 3 and len(words) == 3:
        return (
            cash > 0
            and indexed[0][-40:] == manager[2:]
            and address(words[0]) == wallet
            and words[2] == cash
        )
    if topic == SWAP and len(indexed) == 2 and len(words) == 5:
        return signed(words[1]) == -cash and (
            ausd_leg(logs, wallet, peer, signed(words[0]))
            if cash > 0
            else ausd_leg(logs, peer, wallet, -signed(words[0]))
        )
    if (
        topic == EXCHANGE
        and len(indexed) == 1
        and len(words) == 4
        and indexed[0][-40:] == wallet[2:]
    ):
        sold, bought = words[1], words[3]
        return (
            bought == cash and ausd_leg(logs, wallet, peer, sold)
            if cash > 0
            else sold == -cash and ausd_leg(logs, peer, wallet, bought)
        )
    return False


def classify(events, receipts, config, transfer_matches, matched_agora):
    pools = pool_contracts(config)
    groups = defaultdict(list)
    for event in events:
        if (
            event["chain"] == "ethereum"
            and event["line_id"] == "unclassified"
            and event["token"] == USDC
        ):
            amount = Decimal(event["amount_usd"])
            if amount:
                wallet, peer = (
                    (event["to"], event["from"]) if amount > 0 else (event["from"], event["to"])
                )
                groups[event["tx_hash"], wallet, peer, amount].append(event)

    for (tx, wallet, peer, amount), proposed in groups.items():
        if len(proposed) != 1:
            continue
        event = proposed[0]
        if (proof := ISSUER_PAYOUTS.get(tx)) and wallet == agora.HOLDER:
            block, expected, label = proof
            if (event["block"], amount) != (block, expected):
                raise ValueError(f"{label} differs from its reviewed cash transfer")
            event.update(line_id="allocation-changes", reason=label)
            continue

        if matched := matched_agora.get(event["id"]):
            if (
                Decimal(matched["amount"]) != amount
                or wallet != agora.HOLDER
                or peer not in AGORA_CASH_PEERS
            ):
                raise ValueError("Agora delivery proof differs from pinned cash")
            event.update(
                line_id="allocation-changes",
                reason="Exact USDC settlement against verified AUSD delivery",
                classification_evidence=matched,
            )
            continue

        logs = receipts.get(tx, [])
        raw = int(amount * 10**6)
        if not any(transfer_matches(event, log, abs(raw)) for log in logs):
            continue
        if peer == AUSD_EXCHANGE:
            sender, receiver = (wallet, peer) if raw > 0 else (peer, wallet)
            if ausd_leg(logs, sender, receiver, abs(raw)):
                event.update(
                    line_id="allocation-changes", reason="Same-transaction USDC/AUSD exchange"
                )
        elif peer in pools:
            matches = [log for log in logs if pool_event(log, peer, wallet, pools[peer], raw, logs)]
            if len(matches) == 1:
                event.update(
                    line_id="allocation-changes",
                    reason="Verified pool cash leg for liquidity or AUSD conversion",
                    classification_evidence={
                        "pool_event": f"ethereum:{tx}:{int(matches[0]['logIndex'], 16)}",
                    },
                )


def match_agora(scan):
    """Match only exact, nonoverlapping issuer groups within the observed period."""
    from collections import Counter

    from .transaction_scan import validate

    report = validate(scan)
    if report["chains"].get("ethereum", {}).get("status") != "available":
        return {}
    # (redemption, cash leg, address generation). Generations never pair.
    routes = {
        (AUSD, agora.HOLDER, agora.REDEEM_WALLET): (True, True, 0),
        (USDC, agora.WALLET, agora.HOLDER): (True, False, 0),
        (USDC, agora.HOLDER, agora.WALLET): (False, True, 0),
        (AUSD, "0xbe009e220f0c8fc5749ac4632a3e51706f1dca4f", agora.HOLDER): (False, False, 0),
        (AUSD, agora.HOLDER, AGORA_REDEEM_2026_11): (True, True, 1),
        (USDC, AGORA_PAYER_2026_11, agora.HOLDER): (True, False, 1),
        (USDC, agora.HOLDER, AGORA_MINT_2026_11): (False, True, 1),
        (AUSD, AGORA_DELIVERER_2026_11, agora.HOLDER): (False, False, 1),
    }
    legs = defaultdict(list)
    for event in report["events"]:
        route = routes.get((event["address"], event["sender"], event["receiver"]))
        if (
            route is not None
            and event["chain"] == "ethereum"
            and event["topic0"] == TRANSFER_TOPIC0
            and event["topic3"] is None
            and len(event["data"]) == 66
            and int(event["data"], 16) > 0
        ):
            legs[route].append(event)

    result = {}
    for redemption, generation in ((r, g) for r in (True, False) for g in (0, 1)):
        pending = legs[redemption, True, generation]
        candidates = []
        for delivery in legs[redemption, False, generation]:
            eligible = [
                event
                for event in pending
                if 0 <= delivery["timestamp"] - event["timestamp"] <= 48 * 3600
                and (event["block"], event["log_index"])
                < (delivery["block"], delivery["log_index"])
            ]
            target = int(delivery["data"], 16)
            for i in range(len(eligible)):
                total = 0
                for j in range(i, len(eligible)):
                    total += int(eligible[j]["data"], 16)
                    if total >= target:
                        if total == target:
                            candidates.append((delivery, eligible[i : j + 1]))
                        break
        uses = Counter(
            event["id"] for delivery, group in candidates for event in [delivery, *group]
        )
        for delivery, group in candidates:
            if any(uses[event["id"]] != 1 for event in [delivery, *group]):
                continue
            cash, position = ([delivery], group) if redemption else (group, [delivery])
            for event in cash:
                units = int(event["data"], 16)
                result[event["id"]] = {
                    "amount": str(Decimal(units if redemption else -units) / 10**6),
                    "position_events": [leg["id"] for leg in position],
                }
    return result
