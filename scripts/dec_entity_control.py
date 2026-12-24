"""Offline diagnostic on retained December publications. No DB or release writes."""

import csv
import json
from decimal import Decimal as D
from pathlib import Path

from scripts import stage_sheet_december_decisions as stage

MONTHS = [f"2026-{i:02}" for i in range(1, 12)]
ROOT = Path(__file__).parent


def run(name, calculate, output=ROOT):
    evidence = json.loads(
        (ROOT / f"dec_{name}_evidence.json").read_text(), parse_float=D, parse_int=D
    )
    scope = {(name, v) for v in ("income", "balance-sheet", "cash-flow")}
    root = stage.approved.ROOT
    manifest = stage.approved.release_manifest(root, evidence["release"])
    docs = {
        meta["view"]: stage.by_id(
            stage.approved.validate_statement(
                (root / "statements" / (meta["revision"] + ".json")).read_bytes(), meta
            )
        )
        for meta in manifest["statements"]
        if (meta["prime"], meta["view"]) in scope
    }
    receipts = evidence.get("ethereum_receipts", [])
    if len({(e["tx"], e["index"]) for e in receipts}) != len(receipts):
        raise ValueError("Duplicate transfer log")
    results = []
    for m in MONTHS:

        def get(view, key, month=m):
            c = docs[view][key]["values"][month]
            # For these missing children only, the retained partial parent
            # contains no contribution. The caller supplies replacement evidence.
            if (
                name in {"obex", "osero"}
                and month in {"2026-10", "2026-11"}
                and key in {"assets.receivables", "assets.other", "liabilities.payables"}
                and c["value"] is None
                and c["known_value"] is None
            ):
                return D(0)
            return D(c["value"] if c["value"] is not None else c["known_value"])

        def bs(k, month=m):
            return get("balance-sheet", k, month)

        def cf(k, month=m):
            return get("cash-flow", k, month)

        def inc(k, month=m):
            return get("income", k, month)

        if m < evidence["start"]:
            continue
        row = calculate(m, bs, cf, inc, evidence)
        a = bs("assets.total") + row["asset change"]
        liabilities = bs("liabilities.total") + row["liability change"]
        eq = bs("equity.total") + row["equity change"]
        cash = cf("net-cash-change") + row["operating change"] + row["investing change"]
        assert abs(
            bs("assets.total") - bs("liabilities.total") - bs("equity.total") - bs("balance-gap")
        ) < D(".01")
        assert abs(cf("measured-change") - cf("net-cash-change") - cf("reconciliation-gap")) < D(
            ".01"
        )
        results.append(
            {
                "prime": name,
                "month": m,
                "original BS": bs("balance-gap"),
                "local BS": a - liabilities - eq,
                "original CF": cf("reconciliation-gap"),
                "local CF": cf("measured-change") - cash,
                "assets": a,
                "liabilities": liabilities,
                "equity": eq,
                "cash change": cash,
                "net income": inc("statement.net_income") + row.get("income change", 0),
                "operating cash": cf("net-operating") + row["operating change"],
                "investing cash": cf("net-investing") + row["investing change"],
                "financing cash": cf("net-financing"),
                **row,
            }
        )
    with (output / f"dec_{name}_checks.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=results[0], lineterminator="\n")
        writer.writeheader()
        for row in results:
            writer.writerow({k: round(v, 6) if isinstance(v, D) else v for k, v in row.items()})
    return results
