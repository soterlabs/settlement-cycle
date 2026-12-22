"""Earned-month funding adjustments from our retained native correction journals.

Reaggregate daily old/new borrowing charges, not reference statement cells.
The journal's net instruction is checked against the original settlement post.
Gross credits already refunded remain costs of their earning month; they must
not be reduced to the outstanding cash settlement adjustment a second time.
"""

import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
from pathlib import Path

from ..sky_rerun_exclusions import DECISION as RERUN_DECISION
from ..sky_rerun_exclusions import months as rerun_months
from ..verification import digest
from .official_sources import load, text
from .posted_demand import number, source_tables

ROOT = Path(__file__).resolve().parents[4]
PROOFS = (
    "reconciliation/2026-10/sde_inflight_cof.json",
    "reconciliation/2026-10/async_deposit_cof.json",
)


def daily_adjustments(sources):
    result = defaultdict(Decimal)
    with localcontext() as context:
        context.prec = 100
        for source in sources:
            seen = set()
            for r in source["daily"]:
                day = date.fromisoformat(r["date"])
                identity = day, r.get("venue", "combined")
                if identity in seen or day.year != 2026 or day.month > 9:
                    raise ValueError("Duplicate or out-of-scope funding correction day")
                seen.add(identity)
                old = number(r.get("frozen_charge", r.get("old_charge")))
                new = number(r["corrected_charge"])
                if min(old, new) < 0 or abs(old - new - number(r["credit_to_grove"])) > Decimal(
                    "1e-18"
                ):
                    raise ValueError("Retained native funding bridge is inconsistent")
                result[str(day)[:7]] += new - old
    return dict(result)


@lru_cache(maxsize=1)
def grove():
    sources = [json.loads((ROOT / path).read_text()) for path in PROOFS]
    journal = json.loads((ROOT / "reconciliation/2026-01_to_2026-09/data.json").read_text())
    if journal["earning_window"] != ["2026-01", "2026-09"]:
        raise ValueError("Funding correction journal window differs")
    rows, ref = source_tables(28405, lambda t: t["heading"] == "Proposed corrections")
    row = [r for r in rows[1:] if r[0] == "Grove"]
    if len(row) != 1:
        raise ValueError("Grove settlement correction control is ambiguous")
    sky = sum(
        (
            number(r["amount"])
            for r in journal["items"]
            if r["prime"] == "grove" and r["field"] == "sky_adj"
        ),
        Decimal(0),
    )
    if (
        sky != number(row[0][rows[0].index("Sky-share adjustment")])
        or number(row[0][rows[0].index("Send-only refund")]) != 0
    ):
        raise ValueError("Funding journal does not match the posted correction instruction")
    for path, source, item_id in zip(
        PROOFS, sources, ("grove-redemption-transit", "grove-issued-deposits"), strict=True
    ):
        parts = daily_adjustments([source])
        already = Decimal(0)
        for month, delta in parts.items():
            control = source["months"][month]
            if isinstance(control, dict):
                gross_credit = number(control["gross_credit"])
                already += number(control["already_recorded_credit"])
            else:
                gross_credit = number(control)
            if abs(delta + gross_credit) > Decimal("1e-18"):
                raise ValueError("Daily funding deltas differ from native monthly bridge")
        selected = [r for r in journal["items"] if r["id"] == item_id and r["source"] == path]
        if len(selected) != 1 or abs(
            sum(parts.values(), Decimal(0)) + already - number(selected[0]["unrounded"])
        ) > Decimal("1e-18"):
            raise ValueError("Native funding proof does not explain the approved journal component")
    values = daily_adjustments(sources)
    june = load(28038)
    body = text(next(p["cooked"] for p in june["posts"] if p["post_number"] == 1))
    section = re.search(
        r"Grove Settlement for June 2026(.*?)(?=Grove Settlement (?:Mint|Send))", body, re.I
    )
    negative = (
        re.findall(r"Grove Share\s*:\s*-([\d,]+(?:\.\d+)?)\s*USDS", section[1], re.I)
        if section
        else []
    )
    if len(negative) != 1:
        raise ValueError("June negative supply share is not uniquely sourced")
    # Reviewed D-258: the full Sky charge was minted and the negative prime
    # share was also withheld. With no refund, this is an additional June cost.
    values["2026-06"] = values.get("2026-06", Decimal(0)) + number(negative[0])
    # D-291: the Base rate is what Sky charged; what the 2 September re-run
    # of the July report added is left out.
    for month, excluded in rerun_months("grove").items():
        values[month] = values.get(month, Decimal(0)) + excluded
    return dict(
        months={m: str(v.quantize(Decimal(".01"))) for m, v in values.items()},
        source_refs=[*PROOFS, ref, june["content_sha256"], RERUN_DECISION],
        input_hash=digest(dict(sources=sources, journal=journal)),
        basis="daily_native_funding_charge_corrections_and_unrefunded_double_withholding_less_rerun_additions",
    )
