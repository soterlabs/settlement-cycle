"""Read-only month-end cash capture on RPC-only chains; no publication.

Writes one checkpoint per chain. A complete capture covers the named registry,
not all possible tokens, and does not assert zero bridge transit or complete
transfer history. Existing API cash figures are not overwritten by this job.
"""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from importlib.resources import files
from pathlib import Path

from dotenv import load_dotenv

from settle.revenue.balance_sheet_sources import CHAIN_IDS, Reader, boundary, rpc
from settle.revenue.cash_flow.config import load
from settle.revenue.verification import digest


def capture(chain, cutoff, registry, cfg):
    # Explicit public read-only fallback; credentials/URLs never enter evidence.
    endpoints = {
        "xlayer": "https://rpc.xlayer.tech",
        "gnosis": "https://rpc.gnosischain.com",
        "bsc": "https://bsc-dataseed.bnbchain.org",
    }
    os.environ.setdefault(chain.upper() + "_RPC", endpoints[chain])
    CHAIN_IDS.update(bsc=56, gnosis=100)
    pin = boundary(chain, cutoff)
    reader = Reader({chain: pin})
    rows = []
    for token, meta in registry[chain]["tokens"].items():
        for owner in cfg["wallets"][chain]:
            try:
                code = reader.code(chain, token)
                if code != "0x" and reader.number(chain, token, "decimals()") != meta["decimals"]:
                    raise ValueError("Token decimals mismatch")
                raw = reader.balance(chain, token, owner)
                with localcontext() as ctx:
                    ctx.prec = 100
                    value = str(D(raw) / 10 ** meta["decimals"])
                rows.append(
                    dict(
                        owner=owner,
                        token=token,
                        **meta,
                        raw=str(raw),
                        value=value,
                        status="available",
                    )
                )
            except Exception as error:
                rows.append(
                    dict(
                        owner=owner,
                        token=token,
                        **meta,
                        value=None,
                        status="unavailable",
                        reason=type(error).__name__,
                    )
                )
    # Native xDAI is cash on Gnosis; native BNB/OKB are not stablecoin cash.
    if chain == "gnosis":
        for owner in cfg["wallets"][chain]:
            try:
                raw = rpc(chain, "eth_getBalance", [owner, hex(pin["block"])])
                rows.append(
                    dict(
                        owner=owner,
                        token="native",
                        symbol="xDAI",
                        decimals=18,
                        raw=raw,
                        value=str(D(int(raw, 16)) / 10**18),
                        status="available",
                    )
                )
            except Exception as error:
                rows.append(
                    dict(
                        owner=owner,
                        token="native",
                        value=None,
                        status="unavailable",
                        reason=type(error).__name__,
                    )
                )
    with localcontext() as ctx:
        ctx.prec = 100
        known = sum((D(r["value"]) for r in rows if r["status"] == "available"), D(0))
    return dict(
        chain=chain,
        cutoff=str(cutoff),
        pin=pin,
        registry=registry[chain],
        registry_hash=digest(registry),
        cash_config_revision=cfg["revision"],
        status=(
            "available"
            if rows and all(r["status"] == "available" for r in rows)
            else "partial"
            if any(r["status"] == "available" for r in rows)
            else "unavailable"
        ),
        known_value=str(known) if any(r["status"] == "available" for r in rows) else None,
        balances=rows,
        reads=reader.reads,
        scope="Named registry cash only; transfer history and bridge transit not certified",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cutoff", type=date.fromisoformat, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--env-file")
    args = p.parse_args()
    load_dotenv(args.env_file)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    registry = json.loads(
        files("settle.revenue").joinpath("spark_cash_gap_tokens.v1.json").read_text()
    )
    cfg = load()

    def run(chain):
        path = args.output_dir / (chain + "-" + str(args.cutoff) + ".json")
        try:
            result = capture(chain, args.cutoff, registry, cfg)
        except Exception as error:
            result = dict(
                chain=chain,
                cutoff=str(args.cutoff),
                status="unavailable",
                reason=type(error).__name__,
            )
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result))
        tmp.replace(path)
        print(
            json.dumps(
                {
                    k: v
                    for k, v in result.items()
                    if k in ["chain", "status", "known_value", "reason"]
                }
            ),
            flush=True,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(run, registry))


if __name__ == "__main__":
    main()
