"""Grove allocator, Sky-direct and PAU allocation cash boundaries."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

from ...compute.grove_buidl_subscriptions import DEPOSIT_WALLET
from ...domain.sde import load_sde_table
from ...extract._keccak import keccak256
from ...extract.transfer_logs import TRANSFER_TOPIC0
from ...normalize import allocation_basin as basin
from ...normalize import allocation_paxos as paxos
from ...normalize.allocation_async_vaults import DEPOSIT_REQUEST, WITHDRAW
from ...normalize.redemption_settlements import policy_for
from ..cash_flow.collector import rpc
from . import grove_venue_cash

# Each buffer belongs to a specific AllocatorVault. Use its actual USDS
# Draw/Wipe event, whose wad includes the effects of the Vat rate.
VAULTS = {
    "0x629ad4d779f46b8a1491d3f76f7e97cb04d8b1cd": "0x26512a41c8406800f21094a7a7a0f980f6e25d43",
    "0x436dabce608f73bea2b75fba35bffe72739697d5": "0xf739a30c74927dc6cfa3b67e4933872a1fc5f4eb",
}
OPERATIONS = {
    "0x" + keccak256(signature.encode()).hex(): sign
    for signature, sign in (("Draw(address,uint256)", 1), ("Wipe(address,uint256)", -1))
}
GROVE_ALM = "0x491edfb0b8b608044e227225c715981a30f3a44e"
USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
CENTRIFUGE_ESCROW = "0x0665fde254598e307b63f3aae3ccd881a62d4be3"


def address(topic):
    return "0x" + topic[-40:]


def receipt_logs(tx, events, vault, pools, read):
    receipt = read("ethereum", "eth_getTransactionReceipt", [tx])
    if (
        not receipt
        or receipt["transactionHash"].lower() != tx
        or int(receipt["status"], 16) != 1
        or any(event["block"] != int(receipt["blockNumber"], 16) for event in events)
    ):
        raise ValueError("Receipt contradicts pinned Grove cash")
    transfer_indices = {event["log_index"] for event in events}
    return [
        log
        for log in receipt["logs"]
        if log["topics"]
        and (
            grove_venue_cash.relevant_log(log, pools)
            or (log["address"] in VAULTS.values() and log["topics"][0] in OPERATIONS)
            or (log["address"] == vault and log["topics"][0] in {DEPOSIT_REQUEST, WITHDRAW})
            or (
                log["address"] in basin.BASINS
                and log["topics"][0] in {basin.DEPOSIT, basin.WITHDRAW}
            )
            or (
                log["address"] in {USDS, USDC}
                and log["topics"][0] == TRANSFER_TOPIC0
                and int(log["logIndex"], 16) in transfer_indices
            )
        )
    ]


def collect(evidence, config, read=rpc):
    wallets = config["wallets"]["ethereum"]
    vault = jtrsy_vault(config)
    pools = grove_venue_cash.pool_contracts(config)
    cash_venues = set(pools) | {grove_venue_cash.AUSD_EXCHANGE}
    batches = defaultdict(list)
    for event in evidence["chains"].get("ethereum", {}).get("events", []):
        if event["address"] not in {USDS, USDC} or event["topic0"] != TRANSFER_TOPIC0:
            continue
        sender, receiver = address(event["topic1"]), address(event["topic2"])
        allocator = event["address"] == USDS and (
            (sender in wallets and receiver in VAULTS) or (sender in VAULTS and receiver in wallets)
        )
        centrifuge = event["address"] == USDC and {sender, receiver} == {
            GROVE_ALM,
            CENTRIFUGE_ESCROW,
        }
        basin_cash = basin_route(sender, receiver, event["address"])
        venue_cash = event["address"] == USDC and bool({sender, receiver} & cash_venues)
        if int(event["data"], 16) and (allocator or centrifuge or basin_cash or venue_cash):
            batches[event["tx_hash"]].append(event)
    with ThreadPoolExecutor(max_workers=8) as executor:
        logs = executor.map(lambda tx: receipt_logs(tx, batches[tx], vault, pools, read), batches)
        return dict(zip(batches, logs, strict=True))


def verified_draws(events, receipts, wallets):
    matches = {}
    legs = defaultdict(list)
    for event in events:
        if event["line_id"] != "usds-drawn" or event["chain"] != "ethereum":
            continue
        amount = Decimal(event["amount_usd"])
        sender, receiver = event["from"], event["to"]
        wallet, buffer = (receiver, sender) if amount > 0 else (sender, receiver)
        if buffer in VAULTS and wallet in wallets and event["token"] == USDS:
            legs[event["tx_hash"], VAULTS[buffer], wallet, amount].append(event)
    for (tx, vault, wallet, amount), proposed in legs.items():
        logs = receipts.get(tx, [])
        units = int(abs(amount) * 10**18)
        sign = 1 if amount > 0 else -1
        ops = [
            log
            for log in logs
            if log["address"] == vault
            and OPERATIONS.get(log["topics"][0]) == sign
            and len(log["topics"]) == 2
            and address(log["topics"][1]) == wallet
            and int(log["data"], 16) == units
        ]
        if len(ops) != 1 or len(proposed) != 1:
            continue
        event = proposed[0]
        if any(matches_transfer(event, log, units) for log in logs):
            matches[event["id"]] = f"ethereum:{tx}:{int(ops[0]['logIndex'], 16)}"
    return matches


def matches_transfer(event, log, units):
    return (
        log["address"] == event["token"]
        and len(log["topics"]) == 3
        and log["topics"][0] == TRANSFER_TOPIC0
        and int(log["logIndex"], 16) == event["log_index"]
        and address(log["topics"][1]) == event["from"]
        and address(log["topics"][2]) == event["to"]
        and int(log["data"], 16) == units
    )


def jtrsy_vault(config):
    return next(
        (venue["centrifuge_vault"].lower() for venue in config["venues"] if venue["id"] == "E9"),
        None,
    )


def jtrsy_escrow_cash(events, receipts, vault):
    candidates = defaultdict(list)
    for event in events:
        if (
            event["chain"] == "ethereum"
            and event["token"] == USDC
            and {event["from"], event["to"]} == {GROVE_ALM, CENTRIFUGE_ESCROW}
        ):
            candidates[event["tx_hash"], Decimal(event["amount_usd"])].append(event)
    for (tx, amount), proposed in candidates.items():
        units = int(abs(amount) * 10**6)
        topic = WITHDRAW if amount > 0 else DEPOSIT_REQUEST
        owners = slice(2, 4) if amount > 0 else slice(1, 3)
        asset_word = slice(2, 66) if amount > 0 else slice(66, 130)
        logs = receipts.get(tx, [])
        actions = [
            log
            for log in logs
            if log["address"] == vault
            and log["topics"][0] == topic
            and len(log["topics"]) == 4
            and all(address(topic) == GROVE_ALM for topic in log["topics"][owners])
            and len(log["data"]) == 130
            and int(log["data"][asset_word], 16) == units
        ]
        if (
            len(proposed) == len(actions) == 1
            and units > 0
            and any(matches_transfer(proposed[0], log, units) for log in logs)
        ):
            yield proposed[0], actions[0]


def basin_route(sender, receiver, token):
    if token not in basin.DECIMALS:
        return False
    return (sender == basin.HOLDER and (receiver == basin.ESCROW or receiver in basin.BASINS)) or (
        receiver == basin.HOLDER and (sender == basin.ESCROW or sender in basin.BASINS)
    )


def classify_basin_cash(events, receipts):
    candidates = defaultdict(list)
    for event in events:
        if event["chain"] == "ethereum" and basin_route(event["from"], event["to"], event["token"]):
            candidates[event["tx_hash"], event["token"], Decimal(event["amount_usd"])].append(event)

    for (tx, token, amount), proposed in candidates.items():
        units = int(abs(amount) * 10 ** basin.DECIMALS[token])
        topic = basin.WITHDRAW if amount > 0 else basin.DEPOSIT
        logs = receipts.get(tx, [])
        actions = [
            log
            for log in logs
            if log["address"] in basin.BASINS
            and len(log["topics"]) == 4
            and log["topics"][0] == topic
            and address(log["topics"][1]) == token
            and all(address(owner) == basin.HOLDER for owner in log["topics"][2:])
            and len(log["data"]) == 130
            and int(log["data"][2:66], 16) == units
            and int(log["data"][66:], 16) > 0
        ]
        if len(proposed) != 1 or len(actions) != 1 or not units:
            continue
        event, action = proposed[0], actions[0]
        counterparty = event["to"] if amount < 0 else event["from"]
        venue = basin.BASINS[action["address"]]
        matching_route = counterparty == action["address"] or (
            counterparty == basin.ESCROW and venue == "E_JTRSY_BASIN"
        )
        if (
            matching_route
            and event["line_id"] in {"unclassified", "allocation-changes"}
            and any(matches_transfer(event, log, units) for log in logs)
        ):
            event.update(
                line_id="allocation-changes",
                reason="Verified PAU Basin cash deposit or withdrawal",
                classification_evidence={
                    "venue": venue,
                    "basin_event": f"ethereum:{tx}:{int(action['logIndex'], 16)}",
                },
            )


def classify(events, evidence, config, native):
    receipts = evidence.get("grove_sky_cash", {})
    proofs = verified_draws(events, receipts, config["wallets"]["ethereum"])
    raw = {event["id"]: event for event in events}
    venues = {venue["id"]: venue for venue in config["venues"]}
    table = load_sde_table()
    if not {"E8", "E9", "E10"} <= {
        rule.venue_id for rule in table.entries if rule.prime_id == "grove"
    }:
        raise ValueError("Missing Grove Sky-direct cash policy")
    direct = {}
    for venue in ("E8", "E9"):
        pos = (native or {}).get("positions", {}).get(venue, {})
        cash = pos.get("evidence", {}).get("reconstruction", {}).get("centrifuge_cash", {})
        for collection in cash.get("collections", []):
            underlying = venues[venue]["underlying"]
            day = date.fromisoformat(collection["date"])
            rule = table.overlaps_venue("grove", venue, day, day)
            # The capped JAAA position has one separately identified Sky
            # redemption. Do not attribute ordinary JAAA deposits to Sky.
            if not rule or (
                rule.kind != "fixed"
                and (day != rule.usdc_settlement_date or collection["direction"] != -1)
            ):
                continue
            keys = [
                f"ethereum:{collection['transaction']}:{index}"
                for index in collection["cash_transfer_log_indices"]
            ]
            legs = [raw.get(key) for key in keys]
            expected = (
                -collection["direction"]
                * Decimal(collection["cash_raw"])
                / 10 ** underlying["decimals"]
            )
            if (
                any(
                    not leg
                    or leg["token"] != underlying["address"].lower()
                    or leg["date"] != str(day)
                    for leg in legs
                )
                or sum(Decimal(leg["amount_usd"]) for leg in legs) != expected
            ):
                raise ValueError("Sky-direct collection differs from pinned Grove cash")
            if direct.keys() & set(keys):
                raise ValueError("Overlapping Grove Sky-direct cash collections")
            direct.update(dict.fromkeys(keys, venue))

    for event, action in jtrsy_escrow_cash(events, receipts, jtrsy_vault(config)):
        day = date.fromisoformat(event["date"])
        rule = table.overlaps_venue("grove", "E9", day, day)
        if rule and rule.kind == "fixed":
            if direct.get(event["id"], "E9") != "E9":
                raise ValueError("Conflicting Sky-direct cash venues")
            direct[event["id"]] = "E9"
            event["classification_evidence"] = {
                "vault_event": f"ethereum:{event['tx_hash']}:{int(action['logIndex'], 16)}",
            }

    buidl = policy_for("grove", "E10")
    for event in events:
        if event["line_id"] == "usds-drawn":
            proof = proofs.get(event["id"])
            event.update(
                line_id="usds-drawn" if proof else "unclassified",
                reason="Exact AllocatorVault Draw/Wipe and USDS transfer"
                if proof
                else "Borrowing-buffer USDS transfer without an exact Grove AllocatorVault Draw/Wipe",
                classification_evidence={"allocator_event": proof} if proof else {},
            )
        if event["chain"] != "ethereum" or event["line_id"] not in {
            "unclassified",
            "allocation-changes",
        }:
            continue
        venue = direct.get(event["id"])
        value = Decimal(event["amount_usd"])
        day = date.fromisoformat(event["date"])
        if (
            value
            and event["token"] == buidl["cash_token"]
            and table.overlaps_venue("grove", "E10", day, day)
            and (
                (value > 0 and event["from"] == buidl["cash_payer"] and event["to"] == GROVE_ALM)
                or (value < 0 and event["to"] == DEPOSIT_WALLET and event["from"] == GROVE_ALM)
            )
        ):
            venue = "E10"
        if venue:
            event.update(
                line_id="sky-direct-cash",
                reason=f"{venue}: Sky-direct allocation cash paid or returned",
            )

        elif (
            event["date"] >= "2026-07-16"
            and value < 0
            and (event["from"], event["to"], event["token"])
            == (paxos.HOLDER, paxos.WALLET, paxos.TOKEN)
        ):
            # The authorized entrypoint takes USDC out of the measured cash
            # perimeter. Robinhood USDG is a position, so its mint is noncash.
            event.update(line_id="allocation-changes", reason="Grove Paxos allocation funding")

    classify_basin_cash(events, receipts)
    grove_venue_cash.classify(
        events, receipts, config, matches_transfer, evidence.get("grove_agora_cash", {})
    )
