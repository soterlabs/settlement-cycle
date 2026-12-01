"""One completed UTC day's ALM token transfers and independent stable balances."""

from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import yaml

from ..domain.primes import Chain
from ..extract import hypersync, rpc
from ..revenue.spark_onchain import certified_boundary
from ..revenue.verification import digest

COLLECTOR_VERSION = digest(Path(__file__).read_text())

ROOT = Path(__file__).resolve().parents[3]
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
# Explicit plain stablecoin universe; yield-bearing receipt tokens are not cash.
CASH = {"USDC", "USDC.e", "USDT", "USDT0", "USDS", "DAI", "PYUSD", "RLUSD", "AUSD", "USDG"}


def configuration(prime):
    doc = yaml.safe_load((ROOT / "config" / f"{prime}.yaml").read_text())
    files = sorted((ROOT / "config").glob("*.yaml"))
    return doc, digest({p.name: p.read_text() for p in files})


def wallet_scope(doc):
    wallets = {
        chain: [values["alm"].lower()]
        for chain, values in doc.get("addresses", {}).items()
        if values.get("alm")
    }
    # Grove's additive allocation system is an ALM, not a downstream Basin wallet.
    extra = doc.get("basin_idle_usds", {}).get("holder")
    if extra:
        wallets.setdefault("ethereum", []).append(extra.lower())
    return {c: sorted(set(ws)) for c, ws in wallets.items()}


def cash_tokens(doc):
    from ..domain.sky_tokens import USDS_BY_CHAIN

    tokens = defaultdict(set)
    for venue in doc.get("venues", []):
        for field in ("token", "underlying"):
            token = venue.get(field, {})
            if token.get("symbol") in CASH:
                tokens[venue["chain"]].add(token["address"].lower())
    for chain in wallet_scope(doc):
        token = USDS_BY_CHAIN.get(Chain(chain))
        if token:
            tokens[chain].add(token.address.hex.lower())
    return tokens


def call(chain, method, params):
    return rpc._post(rpc.rpc_url(Chain(chain)), method, params)


def pin(chain, day):
    n = certified_boundary(chain, day, 64)
    headers = [call(chain, "eth_getBlockByNumber", [hex(b), False]) for b in (n, n + 1)]
    stamp = int(datetime.combine(day, time.max, UTC).timestamp())
    if (
        not all(headers)
        or int(headers[0]["timestamp"], 16) > stamp
        or int(headers[1]["timestamp"], 16) <= stamp
        or headers[1]["parentHash"] != headers[0]["hash"]
    ):
        raise ValueError("Historical boundary mismatch")
    return {"block": n, "hash": headers[0]["hash"], "timestamp": int(headers[0]["timestamp"], 16)}


def balance(chain, token, wallet, boundary):
    params = {"blockHash": boundary["hash"], "requireCanonical": True}
    raw = call(
        chain, "eth_call", [{"to": token, "data": "0x70a08231" + wallet[2:].zfill(64)}, params]
    )
    if raw == "0x" and call(chain, "eth_getCode", [token, params]) == "0x":
        return "0"  # Independently established pre-deployment token balance.
    if not isinstance(raw, str) or len(raw) != 66:
        raise ValueError("Invalid balanceOf response")
    return str(int(raw, 16))


def collect(prime, cutoff):
    config, config_hash = configuration(prime)
    wallets, tokens = wallet_scope(config), cash_tokens(config)
    result = {
        "collector_version": COLLECTOR_VERSION,
        "prime": prime,
        "cutoff": str(cutoff),
        "configuration_hash": config_hash,
        "wallets": wallets,
        "pins": {},
        "events": [],
        "cash": [],
        "errors": [],
        "scope": "Configured ALM ERC20/ERC721 Transfer logs; native gas and ERC1155 not covered",
    }
    for chain, owners in wallets.items():
        try:
            opening, closing = pin(chain, cutoff - timedelta(days=1)), pin(chain, cutoff)
            result["pins"][chain] = {"opening": opening, "closing": closing}
            topics = ["0x" + w[2:].zfill(64) for w in owners]
            scan = hypersync.query_logs(
                chain,
                [
                    {"topics": [[TRANSFER], topics]},
                    {"topics": [[TRANSFER], [], topics]},
                ],
                opening["block"] + 1,
                closing["block"],
                log_fields=[*hypersync._DEFAULT_LOG_FIELDS, "transaction_hash"],
            )
            # query_logs validates full pagination. No missing-range-as-zero fallback.
            if scan.archive_height < closing["block"]:
                raise ValueError("Incomplete indexed range")
            observed = {}
            flows = defaultdict(int)
            for row in scan.rows:
                if (
                    row.topic0 != TRANSFER
                    or not row.transaction_hash
                    or not row.topic1
                    or not row.topic2
                    or not opening["block"] < row.block_number <= closing["block"]
                ):
                    raise ValueError("Malformed transfer identity")
                sender, recipient = "0x" + row.topic1[-40:].lower(), "0x" + row.topic2[-40:].lower()
                nft = row.topic3 is not None
                for wallet in owners:
                    if wallet not in (sender, recipient):
                        continue
                    identity = f"{chain}:{row.transaction_hash.lower()}:{row.log_index}:{wallet}"
                    amount = 1 if nft else int(row.data, 16)
                    event = {
                        "event_id": identity,
                        "chain": chain,
                        "wallet": wallet,
                        "token": row.address.lower(),
                        "transaction_hash": row.transaction_hash.lower(),
                        "log_index": row.log_index,
                        "block": row.block_number,
                        "direction": "self"
                        if sender == recipient
                        else "in"
                        if recipient == wallet
                        else "out",
                        "from": sender,
                        "to": recipient,
                        "amount_raw": str(amount),
                        "token_id": str(int(row.topic3, 16)) if nft else None,
                        "standard": "ERC721" if nft else "ERC20",
                    }
                    if identity in observed and observed[identity] != event:
                        raise ValueError("Conflicting transfer identity")
                    observed[identity] = event
            for event in observed.values():
                if event["standard"] == "ERC20":
                    direction = event["direction"]
                    flows[(event["wallet"], event["token"])] += int(event["amount_raw"]) * (
                        0 if direction == "self" else 1 if direction == "in" else -1
                    )
            # Do not let a reorg during extraction mix logs with pinned state.
            if (
                call(chain, "eth_getBlockByNumber", [hex(closing["block"]), False])["hash"]
                != closing["hash"]
            ):
                raise ValueError("Closing block changed during capture")
            result["events"].extend(observed.values())
            for wallet in owners:
                for token in sorted(tokens[chain]):
                    row = {
                        "identity": f"{chain}:{wallet}:{token}",
                        "chain": chain,
                        "wallet": wallet,
                        "token": token,
                        "net_transfers_raw": str(flows[(wallet, token)]),
                        "opening_raw": None,
                        "closing_raw": None,
                    }
                    try:
                        row["opening_raw"] = balance(chain, token, wallet, opening)
                        row["closing_raw"] = balance(chain, token, wallet, closing)
                    except Exception as exc:
                        row["error_type"] = type(exc).__name__
                    result["cash"].append(row)
        except Exception as exc:
            result["errors"].append({"chain": chain, "error_type": type(exc).__name__})
    result["events"].sort(key=lambda row: row["event_id"])
    result["complete"] = not result["errors"] and len(result["pins"]) == len(wallets)
    return result
