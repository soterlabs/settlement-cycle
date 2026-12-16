#!/usr/bin/env python3
"""Collect the Spark Savings V2 evidence the principal audit replays.

Writes the three files ``scripts/audit_spark_savings_principal.py`` reads
(``spark_savings_v2_liability.json.gz``, ``spark_savings_v2_rates.json`` and
``spark_savings_v2_funding.json.gz``) for the Savings vaults S56, S57, S59 and
S60, from vault deployment through a pinned block per chain:

- liability: every Deposit, Withdraw, Drip and Take the vault emitted, plus the
  vault's state at the pin (supply, assets, chi, rho, vsr, cash balance);
- rates: every ``VsrSet`` the vault emitted;
- funding: per chain, the vaults' Take events and every underlying-token
  transfer between a vault and Spark's ALM proxy, in either direction.

Logs come from HyperSync, state from ``eth_call`` at the pin. Nothing is
interpreted here: the audit replays the contract arithmetic and rejects
histories that do not reproduce the pinned state.

    PYTHONPATH=src:scripts python scripts/collect_spark_savings_evidence.py \\
      --provenance reconciliation/monthly-allocation-controls/spark/2026-10/provenance.json \\
      --output-dir /tmp/spark-savings-2026-10
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from audit_spark_savings_liability import TOPICS
from audit_spark_savings_principal import TRANSFER, VSR

from settle.extract._keccak import keccak256

VENUES = ("S56", "S57", "S59", "S60")
STATE_CALLS = ("totalSupply()", "totalAssets()", "assetsOutstanding()", "chi()", "rho()", "vsr()")
LOG_FIELDS = ["block_number", "log_index", "address", "topic0", "topic1", "topic2", "topic3", "data",
              "transaction_hash"]
FILES = {
    "liability": "spark_savings_v2_liability.json.gz",
    "rates": "spark_savings_v2_rates.json",
    "funding": "spark_savings_v2_funding.json.gz",
}
TAKE = next(topic for topic, name in TOPICS.items() if name == "take")


def selector(signature: str) -> str:
    return "0x" + keccak256(signature.encode()).hex()[:8]


def word(address: str) -> str:
    return "0x" + "0" * 24 + address[2:].lower()


def vaults(prime) -> list[dict[str, Any]]:
    """The Savings vaults and the ALM they lend to, from the Spark config."""
    out = []
    for venue_id in VENUES:
        venue = next(v for v in prime.venues if v.id == venue_id)
        chain = venue.chain.value
        out.append({
            "venue": venue_id,
            "chain": chain,
            "vault": str(venue.token.address).lower(),
            "underlying": str(venue.underlying.address).lower(),
            "decimals": venue.underlying.decimals,
            "alm": str(prime.alm[venue.chain]).lower(),
        })
    return out


def _rows(rows: Iterable) -> list[dict[str, Any]]:
    out = [r if isinstance(r, dict) else asdict(r) for r in rows]
    return sorted(out, key=lambda r: (r["block_number"], r["log_index"]))


def build(specs, pins, *, logs: Callable, state: Callable) -> dict[str, list[dict[str, Any]]]:
    """Assemble the three evidence documents.

    ``logs(chain, selections, to_block)`` returns log rows (LogRow or dicts with
    LogRow's fields, including transaction_hash); ``state(spec, pin)`` returns
    the pinned state dict.
    """
    liability, rates, funding = [], [], []
    for spec in specs:
        pin = pins[spec["chain"]]
        vault_logs = logs(spec["chain"], [{"address": [spec["vault"]],
                                           "topics": [[*TOPICS, VSR]]}], pin)
        rows = _rows(vault_logs)
        liability.append({
            **{k: spec[k] for k in ("venue", "chain")}, "pin": pin,
            **{k: spec[k] for k in ("vault", "underlying", "decimals", "alm")},
            "state": state(spec, pin),
            "rows": [r for r in rows if r["topic0"] in TOPICS],
        })
        rates.append({"venue": spec["venue"], "chain": spec["chain"], "vault": spec["vault"], "pin": pin,
                      "rows": [r for r in rows if r["topic0"] == VSR]})
    for chain in dict.fromkeys(s["chain"] for s in specs):
        on_chain = [s for s in specs if s["chain"] == chain]
        selections = [{"address": sorted({s["vault"] for s in on_chain}), "topics": [[TAKE]]}]
        for s in on_chain:
            selections += [
                {"address": [s["underlying"]], "topics": [[TRANSFER], [word(s["vault"])], [word(s["alm"])]]},
                {"address": [s["underlying"]], "topics": [[TRANSFER], [word(s["alm"])], [word(s["vault"])]]},
            ]
        rows = {(r["block_number"], r["log_index"]): r for r in _rows(logs(chain, selections, pins[chain]))}
        funding.append({"chain": chain, "pin": pins[chain], "rows": [rows[k] for k in sorted(rows)]})
    return {"liability": liability, "rates": rates, "funding": funding}


def hypersync_logs(chain, selections, to_block):
    from settle.extract.hypersync import query_logs

    return query_logs(chain, selections, 0, to_block, log_fields=LOG_FIELDS).rows


def rpc_state(spec, pin):
    from settle.domain.primes import Address, Chain
    from settle.extract.hypersync import block_timestamp
    from settle.extract.rpc import eth_call

    chain = Chain(spec["chain"])
    vault, underlying = Address.from_str(spec["vault"]), Address.from_str(spec["underlying"])
    out = {name: int(eth_call(chain, vault, selector(name), pin), 16) for name in STATE_CALLS}
    balance = selector("balanceOf(address)") + word(spec["vault"])[2:]
    out["underlying_balance"] = int(eth_call(chain, underlying, balance, pin), 16)
    out["block_timestamp"] = block_timestamp(spec["chain"], pin)
    return out


def write(documents, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for key, name in FILES.items():
        text = json.dumps(documents[key], separators=(",", ":"))
        path = output_dir / name
        if name.endswith(".gz"):
            with gzip.GzipFile(path, "wb", mtime=0) as handle:
                handle.write(text.encode())
        else:
            path.write_text(text)


def main() -> None:
    from dotenv import load_dotenv

    from settle.domain.config import load_prime_by_id

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--provenance", type=Path, help="close provenance; its end-of-month pins are used")
    source.add_argument("--pin", action="append", metavar="CHAIN=BLOCK")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.provenance:
        pins = json.loads(args.provenance.read_text())["pin_blocks_eom"]
    else:
        pins = {chain: int(block) for chain, block in (p.split("=", 1) for p in args.pin)}
    specs = vaults(load_prime_by_id("spark"))
    missing = {s["chain"] for s in specs} - pins.keys()
    if missing:
        raise SystemExit(f"No pin for {sorted(missing)}")
    write(build(specs, pins, logs=hypersync_logs, state=rpc_state), args.output_dir)


if __name__ == "__main__":
    main()
