"""Capture grant primitives; compute no statement cells or settlement results."""

import argparse
import csv
import io
import json
import logging
import zipfile
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

import requests
from dotenv import load_dotenv

from settle.domain.primes import Address, Chain
from settle.extract import rpc
from settle.extract._keccak import keccak256
from settle.extract.input_cache import revenue_input_scope
from settle.revenue.native_contributor import normalize
from settle.revenue.spark_onchain import certified_boundary
from settle.revenue.verification import digest

VEST = "0x6bad07722818ceff1deacc33280dbbfda4939a09"


def selector(signature, argument=None):
    return (
        "0x"
        + keccak256(signature.encode())[:4].hex()
        + (f"{argument:064x}" if argument is not None else "")
    )


@revenue_input_scope
def capture(*, as_of):
    block = certified_boundary("ethereum", as_of, 500)
    contract = Address.from_str(VEST)
    call = selector("awards(uint256)", 1)
    raw = rpc.eth_call(Chain.ETHEREUM, contract, call, block)
    if len(raw) != 514:
        raise ValueError("Invalid contributor award response")
    gem = rpc.eth_call(Chain.ETHEREUM, contract, selector("gem()"), block)
    token = Address.from_str("0x" + gem[-40:])
    decimals_raw = rpc.eth_call(Chain.ETHEREUM, token, selector("decimals()"), block)
    start = int(raw[66:130], 16)
    day = datetime.fromtimestamp(start, UTC).date().isoformat()
    url = f"https://data.binance.vision/data/spot/daily/klines/SPKUSDT/1m/SPKUSDT-1m-{day}.zip"
    response = requests.get(url, timeout=40)
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        if archive.namelist() != [f"SPKUSDT-1m-{day}.csv"]:
            raise ValueError("Unexpected market archive contents")
        rows = list(csv.reader(io.StringIO(archive.read(archive.namelist()[0]).decode())))
    if not rows or any(int(r[0]) < int(rows[0][0]) for r in rows):
        raise ValueError("Market opening candle is not chronological")
    result = dict(
        schema_version=2,
        prime="spark",
        year=2026,
        expense_id="expenses.compensation.spk",
        method="contract_service_seconds_at_launch_minute_vwap",
        status="provisional_reviewed_onchain_grant_with_launch_market_proxy",
        basis="grant_date_value_daily_over_onchain_service_seconds",
        award_read=dict(
            schema_version="dss-vest-award-read.v1",
            chain="ethereum",
            contract=VEST,
            block=block,
            award_id=1,
            call=call,
            result=raw,
            gem_result=gem,
            token_decimals=int(decimals_raw, 16),
            token_decimals_result=decimals_raw,
        ),
        grant_price_evidence=dict(
            schema_version="binance-opening-minute.v1",
            symbol="SPKUSDT",
            source_url=url,
            archive_sha256=sha256(response.content).hexdigest(),
            source_row=0,
            candle=rows[0],
            price_decimals=6,
            policy="Opening-minute quote volume / base volume, six decimal grant-price precision; USDT at $1",
        ),
        source="D-136/D-138 methodology; independently read contributor award 1 and original public launch archive",
    )
    normalize(result)  # Reject a different beneficiary/token or malformed primitive.
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    if args.as_of >= datetime.now(UTC).date():
        parser.error("Use a completed UTC date")
    load_dotenv(args.env_file)
    # Never echo credential-bearing provider diagnostics while preparing inputs.
    logging.getLogger("settle.extract.rpc").setLevel(logging.CRITICAL)
    try:
        data = capture(as_of=args.as_of)
    except Exception as exc:
        print(json.dumps(dict(status="failed", error_type=type(exc).__name__)))
        raise SystemExit(1) from None
    root = Path(__file__).resolve().parents[1] / "src/settle/revenue"
    body = json.dumps(data, indent=2) + "\n"
    revision = digest(data)
    (root / "published_expenses" / (revision + ".json")).write_text(body)
    temporary = root / "contributor_compensation.json.tmp"
    temporary.write_text(body)
    temporary.replace(root / "contributor_compensation.json")
    print(
        json.dumps(
            dict(
                input_revision=revision,
                source_block=data["award_read"]["block"],
                monthly_targets_imported=False,
            )
        )
    )


if __name__ == "__main__":
    main()
