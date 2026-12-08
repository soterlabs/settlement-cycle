"""Skybase GAR earned outside MSC. Receipt dates never determine service months."""

import calendar
import hashlib
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .project import known


def sources(config, root=None):
    """Use versioned Sky summaries already shipped with the job; no BA API reads.

    New monthly summaries become eligible on deployment. Missing summaries remain
    missing, and their absence never means that the GAR programme ended.
    """
    policy = config.get("direct_gar")
    if not policy:
        return {}
    root = root or Path(__file__).resolve().parents[4]
    result = {}
    for m in range(1, 13):
        month = f"{config['year']}-{m:02}"
        if month < policy["from"]:
            continue
        path = root / "settlements" / "sky_total" / month / "summary.md"
        if not path.exists():
            continue
        raw = path.read_bytes()
        text = raw.decode()
        matches = re.findall(
            r"^\|\s*\*\*Sky Net Revenue\*\*\s*\|\s*\*\*(-?[\d,]+\.\d{2})\*\*\s*\|\s*$",
            text,
            re.MULTILINE,
        )
        if not text.startswith(f"# SKY_TOTAL — {month}\n") or len(matches) != 1:
            raise ValueError("Skybase GAR Sky net revenue source scope/amount differs")
        snr = Decimal(matches[0].replace(",", ""))
        earned = max(snr, Decimal(0)) * Decimal(policy["share"])
        result[month] = dict(
            sky_net_revenue=str(snr),
            value=str(earned.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)),
            cash_rounded=str(earned.quantize(Decimal(1), rounding=ROUND_HALF_UP)),
            cutoff=f"{month}-{calendar.monthrange(config['year'], m)[1]:02}",
            source_path=str(path.relative_to(root)),
            source_hash=hashlib.sha256(raw).hexdigest(),
        )
    return result


def earned(cutoff, config):
    month = str(cutoff)[:7]
    source = config.get("gar_sources", {}).get(month)
    if source and source["cutoff"] <= str(cutoff):
        return {
            **known(source["value"], refs=[source["source_hash"]]),
            "period_start": month + "-01",
            "period_end": source["cutoff"],
            "sky_net_revenue": source["sky_net_revenue"],
            "share": config["direct_gar"]["share"],
        }
    return known(reason="Full-month Sky net revenue for GAR is not yet available")


def receipt_period(event, config):
    """Only a unique earned-month/whole-USDS match is an automatic GAR receipt."""
    policy = config.get("direct_gar")
    if not policy or (
        event["chain"] != policy["chain"]
        or event["address"] != policy["token"]
        or "0x" + event["topic1"][-40:] != policy["payer"]
        or "0x" + event["topic2"][-40:] != policy["recipient"]
    ):
        return None
    value = Decimal(int(event["data"], 16)) / Decimal(10**18)
    received = datetime.fromtimestamp(event["timestamp"], UTC).date().isoformat()
    matches = [
        month
        for month, source in config.get("gar_sources", {}).items()
        if source["cutoff"] < received and value > 0 and value == Decimal(source["cash_rounded"])
    ]
    return matches[0] if len(matches) == 1 else None
