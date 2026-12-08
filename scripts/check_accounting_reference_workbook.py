"""Check a pinned reference artifact against every cached workbook statement cell.

python scripts/check_accounting_reference_workbook.py --prime skybase --workbook PATH
No provider calls, database writes, macros or workbook formula execution.
"""

import argparse
import hashlib
import json
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

from settle.revenue.cash_flow.model import amount
from settle.revenue.entity.config import load
from settle.revenue.entity.reference import KINDS, frame


def check(prime, workbook):
    config = deepcopy(load(prime))
    source = config["accounting_reference"]
    if hashlib.sha256(workbook.read_bytes()).hexdigest() != source["workbook_sha256"]:
        raise ValueError("Workbook source hash differs")
    # Validate the unmodified reference. Any newer user override is separately
    # tested as a three-statement adjustment, not silently attributed to the sheet.
    config["accounting_reference"].pop("gar_recognition", None)
    book = openpyxl.load_workbook(workbook, data_only=True, read_only=True)
    result = {}
    for kind, prefix in [
        ("income", "Income Statement"),
        ("cash", "Cash Flow Statement"),
        ("balance", "Balance Sheet"),
    ]:
        tab = book[prefix + " - " + prime.capitalize()]
        rows = list(tab.values)
        columns = {
            n: value.date()
            for n, value in enumerate(rows[1])
            if isinstance(value, datetime) and value.year == 2026
        }
        count = 0
        largest_difference = Decimal(0)
        for column, period in columns.items():
            import calendar

            cutoff = period.replace(day=calendar.monthrange(period.year, period.month)[1])
            normalized = frame(config, cutoff, kind)
            by_label = {r["label"]: r for r in normalized}
            for row in rows[2:]:
                if (
                    len(row) <= column
                    or len(row) < 2
                    or not isinstance(row[column], (int, float))
                    or not isinstance(row[1], str)
                ):
                    continue
                label = row[1].strip()
                label = {
                    "Gains (losses) on non-stable assets, net": "Net gains on non-stable assets",
                    "Net increase (decrease) in cash and stablecoin balances": "Net increase in cash and stablecoin balances",
                }.get(label, label)
                entry = by_label.get(label)
                if not entry:
                    continue  # Memos, status/ratio rows and unused funding placeholders.
                actual = amount(entry["metric"])
                expected = Decimal(str(row[column]))
                if actual is None:
                    raise ValueError(
                        f"Reference drops numeric workbook cell: {tab.title}/{period}/{label}"
                    )
                difference = abs(actual - expected)
                # Cached XLSX formula totals can be truncated to ten significant
                # digits; the artifact retains cents. Both display whole dollars.
                if difference > Decimal(".50"):
                    raise ValueError(
                        f"Workbook differs: {tab.title}/{period}/{label}: {expected} vs {actual}"
                    )
                largest_difference = max(largest_difference, difference)
                count += 1
        if not count:
            raise ValueError("No numeric statement cells checked")
        result[KINDS[kind]] = dict(cells=count, largest_cached_difference=str(largest_difference))
    return dict(
        prime=prime,
        commit=source["commit"],
        workbook_sha256=source["workbook_sha256"],
        comparisons=result,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prime", required=True)
    p.add_argument("--workbook", required=True, type=Path)
    args = p.parse_args()
    print(json.dumps(check(args.prime, args.workbook), indent=2))
