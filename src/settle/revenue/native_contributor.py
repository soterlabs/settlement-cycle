"""SPK service expense from the actual award and original launch candle.

No monthly financial statement values are accepted. Claimed tokens do not set
expense timing. Keep legacy authored inputs replayable in expense_inputs.py.
"""

import calendar
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

SPK = "0xc20059e0317de91738d13af027dfc4a50781b066"
VEST = "0x6bad07722818ceff1deacc33280dbbfda4939a09"
RECIPIENT = "0xeff097c5cc7f63e9537188fe381d1360158c1511"


def terms(source):
    proof, price = source["award_read"], source["grant_price_evidence"]
    raw = proof["result"]
    if (
        source.get("schema_version") != 2
        or source.get("prime") != "spark"
        or source.get("year") != 2026
        or source.get("method") != "contract_service_seconds_at_launch_minute_vwap"
        or proof.get("chain") != "ethereum"
        or proof.get("award_id") != 1
        or proof.get("contract") != VEST
        or type(proof.get("block")) is not int
        or proof["block"] <= 0
        or len(raw) != 514
        or proof.get("token_decimals") != 18
        or len(proof.get("gem_result", "")) != 66
        or "0x" + proof["gem_result"][-40:].lower() != SPK
        or int(proof["gem_result"][2:26], 16) != 0
    ):
        raise ValueError("Invalid native contributor award/token scope")
    from ..extract._keccak import keccak256

    if proof.get("call") != "0x" + keccak256(b"awards(uint256)")[:4].hex() + f"{1:064x}":
        raise ValueError("Grant read does not identify award 1")
    if int(proof.get("token_decimals_result", "0x0"), 16) != proof["token_decimals"]:
        raise ValueError("Grant token scale proof differs")
    words = [int(raw[i : i + 64], 16) for i in range(2, len(raw), 64)]
    usr, bgn, cliff, fin, manager, restricted, total, claimed = words
    if (
        usr != int(RECIPIENT, 16)
        or not 0 < bgn <= cliff <= fin
        or fin == bgn
        or max(bgn, cliff, fin) >= 2**48
        or manager >= 2**160
        or restricted > 1
        or not 0 < total < 2**128
        or not 0 <= claimed <= total
    ):
        raise ValueError("Contributor award fields do not match the reviewed grant")
    candle = price["candle"]
    if (
        price.get("schema_version") != "binance-opening-minute.v1"
        or price.get("symbol") != "SPKUSDT"
        or len(candle) != 12
        or price.get("price_decimals") != 6
        or not price.get("source_url", "").startswith(
            "https://data.binance.vision/data/spot/daily/klines/SPKUSDT/1m/"
        )
        or len(price.get("archive_sha256", "")) != 64
        or any(c not in "0123456789abcdef" for c in price["archive_sha256"])
        or price.get("source_row") != 0
    ):
        raise ValueError("Invalid grant-date market evidence")
    # The source archive uses microseconds; the first public trading minute
    # follows the award start on the same UTC date. USDT is at the approved $1.
    stamp = int(candle[0]) // 1_000_000
    if int(candle[6]) - int(candle[0]) != 59_999_999 or stamp % 60:
        raise ValueError("Grant price source is not a one-minute candle")
    if (
        datetime.fromtimestamp(stamp, UTC).date() != datetime.fromtimestamp(bgn, UTC).date()
        or not 0 <= stamp - bgn < 86400
    ):
        raise ValueError("Opening candle is outside the grant date")
    volume, quote = Decimal(candle[5]), Decimal(candle[7])
    if not volume.is_finite() or not quote.is_finite() or min(volume, quote) <= 0:
        raise ValueError("Invalid launch-minute trading volumes")
    with localcontext() as context:
        context.prec = 100
        grant_price = (quote / volume).quantize(Decimal(".000001"), rounding=ROUND_HALF_UP)
        tokens = Decimal(total) / 10**18
    if grant_price <= 0:
        raise ValueError("Grant market value must be positive")
    return dict(tokens=tokens, price=grant_price, start=bgn, end=fin)


def interval(source, start, end):
    grant = terms(source)
    elapsed = max(
        0, min(int(end.timestamp()), grant["end"]) - max(int(start.timestamp()), grant["start"])
    )
    with localcontext() as context:
        context.prec = 100
        return (
            grant["tokens"] * grant["price"] * elapsed / (grant["end"] - grant["start"])
        ).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def monthly(source, month, cutoff=None):
    year, number = map(int, month.split("-"))
    start = datetime(year, number, 1, tzinfo=UTC)
    last = date(year, number, calendar.monthrange(year, number)[1])
    if cutoff is not None:
        if cutoff < start.date():
            raise ValueError("Grant cutoff precedes its month")
        last = min(last, cutoff)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), UTC)
    return str(interval(source, start, end))


def normalize(source):
    if "months" in source or "schedule" in source:
        raise ValueError("Native grant input must contain primitives, not monthly targets")
    grant = terms(source)
    result = deepcopy(source)
    result["months"] = {f"2026-{m:02}": monthly(source, f"2026-{m:02}") for m in range(1, 13)}
    result["schedule"] = dict(
        method=source["method"],
        tokens=str(grant["tokens"]),
        grant_price_usd=str(grant["price"]),
        service_start=datetime.fromtimestamp(grant["start"], UTC).isoformat(),
        duration_seconds=grant["end"] - grant["start"],
        noncash=True,
        source="Pinned DssVest award and original Binance opening-minute volumes",
    )
    return result
