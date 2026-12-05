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
            if chain not in chain_pins:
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
                burns.extend(cctp.funded_cctp_burns(chain, rows, tracked, verified))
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
    result["known_value"] = (
        str(sum((D(r["value"]) for r in result["routes"].values()), D(0)))
        if result["routes"]
        else None
    )
    result["evidence_hash"] = digest({k: v for k, v in result.items() if k != "evidence_hash"})
    return result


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
