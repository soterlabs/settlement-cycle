"""Closing ALM bridge claims, reusing capital-replay message authentication.

This is a supported subtotal, not certification of every cluster bridge route.
No claim is inferred from a cash-flow residual or equal-sized transfers.
"""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal as D
from decimal import localcontext

from ..domain.config import load_prime_by_id
from ..domain.period import Month, Period
from ..domain.primes import Chain
from ..extract import hypersync, hypersync_store
from ..normalize import allocation_bridges as cctp
from ..normalize.allocation_capital import CapitalBatch
from ..normalize.usds_bridge_transit import collect_transfers
from .cash_flow.config import load
from .verification import digest


# Circle's published CCTP v1 deployments; no arbitrary event emitter is trusted.
# https://developers.circle.com/cctp/v1/evm-smart-contracts (checked 2026-12-05)
CCTP_V1 = {
    "ethereum": (0, "0xbd3fa81b58ba92a82136038b25adec7066af3155"),
    "avalanche_c": (1, "0x6b25532e1060ce10cc3b0a99e5683b91bfde6982"),
    "optimism": (2, "0x2b4069517957735be00cee0fadae88a26365528f"),
    "arbitrum": (3, "0x19330d10d9cc8751218eaf51e8885d058642e08a"),
    "base": (6, "0x1682ae6375c4e4a97e4b583bc394c861a46d8962"),
    "unichain": (10, "0x4e744b28e787c3ad0e810ed65a24461d4ac5a762"),
}


def owned_burn(chain, row, prime):
    if chain.value not in CCTP_V1 or row.address != CCTP_V1[chain.value][1]:
        return False
    words = [int(row.data[i : i + 64], 16) for i in range(2, len(row.data), 64)]
    if len(words) != 5:
        raise ValueError("Malformed canonical CCTP burn")
    destination = next((ch for ch, (domain, _) in CCTP_V1.items() if domain == words[2]), None)
    if destination is None or Chain(destination) not in prime.alm:
        return False
    if "0x" + f"{words[1]:064x}"[-40:] != prime.alm[Chain(destination)].hex:
        return False
    if "0x" + f"{words[3]:064x}"[-40:] != CCTP_V1[destination][1]:
        raise ValueError("Unreviewed destination messenger")
    return True


def collect(cutoff, pins):
    prime = load_prime_by_id("spark")
    chain_pins = {Chain(ch): p["block"] for ch, p in pins.items() if ch != "xlayer"}
    period = Period.from_month(Month(cutoff.year, cutoff.month), chain_pins, as_of=cutoff)
    result = dict(
        cutoff=str(cutoff),
        status="partial",
        quality="supported",
        scope="Canonical USDS and CCTP v1 between configured Spark ALMs; other cluster routes unverified",
        routes={},
        errors={},
        pins=pins,
    )
    try:
        transfers = collect_transfers(prime, period)
        end = int(
            datetime(cutoff.year, cutoff.month, cutoff.day, 23, 59, 59, tzinfo=UTC).timestamp()
        )
        pending = [
            r
            for r in transfers
            if r["sent_at"] <= end and (r["received_at"] is None or r["received_at"] > end)
        ]
        result["routes"]["usds"] = dict(
            value=str(sum((D(r["amount_usds"]) for r in pending), D(0))), claims=pending
        )
    except Exception as exc:
        result["errors"]["usds"] = type(exc).__name__
    try:
        cfg = load()
        burns, batches, verified = [], {}, set()
        for chain, holder in prime.alm.items():
            if chain not in chain_pins or chain.value not in CCTP_V1:
                continue
            logs = hypersync_store.fetch_logs(
                chain.value,
                [
                    {
                        "topics": [
                            [cctp.DEPOSIT_FOR_BURN],
                            [],
                            [],
                            ["0x" + holder.hex[2:].zfill(64)],
                        ]
                    },
                    {"topics": [[cctp.MINT_AND_WITHDRAW], ["0x" + holder.hex[2:].zfill(64)]]},
                ],
                0,
                chain_pins[chain],
                join_mode="JoinAll",
                log_fields=[*hypersync._DEFAULT_LOG_FIELDS, "transaction_hash"],
            )
            grouped = defaultdict(list)
            for row in logs:
                grouped[row.transaction_hash].append(row)
            tracked = {
                (token, holder.hex)
                for token, meta in cfg["tokens"].get(chain.value, {}).items()
                if meta["symbol"] in ("USDC", "USDC.e")
            }
            for tx, rows in grouped.items():
                row = rows[0]
                identity = chain.value + ":" + tx
                batches[identity] = CapitalBatch(
                    identity,
                    datetime.fromtimestamp(row.block_time, UTC).date(),
                    row.block_time,
                    chain.value,
                    row.block_number,
                    (),
                )
                # Ignore payments to external recipients; they are not Spark assets in transit.
                selected_rows = [
                    r
                    for r in rows
                    if r.topic0 != cctp.DEPOSIT_FOR_BURN or owned_burn(chain, r, prime)
                ]
                burns.extend(cctp.funded_cctp_burns(chain, selected_rows, tracked, verified))
        balances = defaultdict(D)
        with localcontext() as ctx:
            ctx.prec = 100
            for batch in cctp.link_cctp(prime, chain_pins, list(batches.values()), burns):
                for movement in batch.movements:
                    balances[movement.account] += movement.change
            claims = {k: str(v) for k, v in balances.items() if v}
            if any(D(v) < 0 for v in claims.values()):
                raise ValueError("Negative CCTP custody claim")
            result["routes"]["cctp_v1"] = dict(
                value=str(sum(map(D, claims.values()), D(0))), claims=claims
            )
    except Exception as exc:
        result["errors"]["cctp_v1"] = type(exc).__name__
    try:
        claims = reviewed_cctp_v2_claims(str(cutoff))
        result["routes"]["cctp_v2_reviewed"] = dict(
            value=str(sum((D(c["amount_usdc"]) for c in claims), D(0))), claims=claims
        )
    except Exception as exc:
        result["errors"]["cctp_v2_reviewed"] = type(exc).__name__
    return seal(result)


def seal(result):
    result["known_value"] = (
        str(sum((D(r["value"]) for r in result["routes"].values()), D(0)))
        if result["routes"]
        else None
    )
    result.pop("evidence_hash", None)
    result["evidence_hash"] = digest(result)
    return result


def reviewed_cctp_v2_claims(cutoff):
    """Reviewed Spark spUSDC CCTP v2 messages burned by the cutoff, minted after it.

    Each pair is bound by its Circle message nonce in the reviewed X Layer
    registry; source and destination legs are already authenticated there.
    """
    from .cash_flow.xlayer_replay import bridge_pairs

    day = datetime.fromisoformat(cutoff).replace(tzinfo=UTC)
    end = int(day.timestamp()) + 86399
    claims = []
    for pair in bridge_pairs()["pairs"]:
        source, destination = pair["source"], pair["destination"]
        if source["timestamp"] <= end < destination["timestamp"]:
            if source["raw_usdc"] != destination["raw_usdc"] or source["raw_usdc"] <= 0:
                raise ValueError("Invalid reviewed CCTP v2 pair")
            claims.append(
                dict(
                    nonce=pair["nonce"],
                    source_chain=source["chain"],
                    source_transaction=source["tx_hash"],
                    source_log_index=source["log_index"],
                    sent_at=source["timestamp"],
                    sender=source["from"],
                    destination_chain=destination["chain"],
                    destination_transaction=destination["tx_hash"],
                    received_at=destination["timestamp"],
                    recipient=destination["to"],
                    amount_usdc=str(D(source["raw_usdc"]) / 10**6),
                )
            )
    return sorted(claims, key=lambda c: (c["sent_at"], c["nonce"]))


def validate(row, cutoff):
    if (
        row["cutoff"] != cutoff
        or row["status"] != "partial"
        or row["evidence_hash"] != digest({k: v for k, v in row.items() if k != "evidence_hash"})
    ):
        raise ValueError("Bridge stock identity differs")
    for key, route in row["routes"].items():
        if key == "cctp_v1":
            values = list(map(D, route["claims"].values()))
        elif key == "usds":
            from datetime import date

            from ..normalize.usds_bridge_transit import validate_transfers

            day = date.fromisoformat(cutoff)
            period = Period.from_month(
                Month(day.year, day.month),
                {Chain(ch): p["block"] for ch, p in row["pins"].items() if ch != "xlayer"},
                as_of=day,
            )
            validate_transfers(load_prime_by_id("spark"), period, route["claims"])
            if any(c["received_at"] is not None for c in route["claims"]):
                raise ValueError("Delivered USDS cannot remain in transit")
            values = [D(c["amount_usds"]) for c in route["claims"]]
        elif key == "cctp_v2_reviewed":
            if route["claims"] != reviewed_cctp_v2_claims(cutoff):
                raise ValueError("CCTP v2 claims differ from the reviewed pair registry")
            values = [D(c["amount_usdc"]) for c in route["claims"]]
        else:
            raise ValueError("Unsupported bridge route")
        if any(not v.is_finite() or v < 0 for v in values) or sum(values, D(0)) != D(
            route["value"]
        ):
            raise ValueError("Bridge claim total differs")
    expected = (
        str(sum((D(r["value"]) for r in row["routes"].values()), D(0))) if row["routes"] else None
    )
    if row["known_value"] != expected:
        raise ValueError("Bridge subtotal differs")
    return row
