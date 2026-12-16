"""Restage D-255 from the approved closing balances and verified payment."""

import gzip
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext

from scripts.approved_dashboard_release import (
    approved,
    candidates,
    digest,
    retained_statements,
    write_release,
)
from settle.revenue import spark_payables
from settle.revenue.balance_sheet import combine
from settle.revenue.cash_flow import partner_share as share
from settle.revenue.cash_flow.config import layout
from settle.revenue.cash_flow.model import CHILDREN, amount, metric, total

BASE = "93ab3716cce312009bcb53f87fd0bbbc25bfc8292fc804225b9869d3711b7755"


def resum(rows, keys):
    for k in keys:
        line = rows[k]
        line["total"] = total([(m, 1, c) for m, c in line["values"].items() if c["status"] != "future"])


def amend(cash, balance):
    rows = {r["id"]: r for r in cash["lines"]}
    bs = {r["id"]: r for r in balance["lines"]}
    partner = next(r for r in layout() if r["id"] == share.LINE)
    partner["values"] = {}
    cash["lines"].insert(cash["lines"].index(rows["expenses-paid"]) + 1, partner)
    rows[share.LINE] = partner
    for m, cell in rows["expenses-paid"]["values"].items():
        paid = m == share.PAID[:7]
        if paid:
            if amount(cell) != Decimal("-928590.34"):
                raise ValueError("Unexpected February expense baseline")
            field = "known_value" if cell["value"] is None else "value"
            cell[field] = str(amount(cell) + share.AMOUNT)
            cell["event_count"] -= 1
            cell["source_paths"].append("excluded:" + share.PAYMENT)
        stale = next(p["stale"] for p in cash["periods"] if p["key"] == m)
        payment = metric(-share.AMOUNT if paid else 0, refs=[share.PAYMENT], complete=not stale,
                         reason="Delayed cash-flow publication" if stale else None)
        payment.update(event_count=int(paid), source_ref=cell["source_ref"])
        partner["values"][m] = payment
        before = rows["payables"]["values"][m]
        after = total([(k, 1, rows[k]["values"][m]) for k in CHILDREN["payables"]])
        if amount(after) != amount(before):
            raise ValueError(f"{m}: partner payment changed cash")
        rows["payables"]["values"][m] = dict(before, **after)
    resum(rows, ["expenses-paid", share.LINE, "payables"])

    line = dict(id="partner_share", label=partner["label"], parent="liabilities", depth=1,
                kind=None, components=[], aggregation="last", values={})
    balance["lines"].insert(balance["lines"].index(bs["total_liabilities"]), line)
    bs[line["id"]] = line
    bs["total_liabilities"]["components"].append({"id": line["id"], "sign": 1})
    for period in balance["periods"]:
        m = period["key"]
        line["values"][m] = share.outstanding(period["actual_cutoff"], period["sources"]["cash"])
        if m >= "2026-02":
            old = bs["payables"]["values"][m]
            new = spark_payables.project(m, balance["periods"], rows, spark_payables.POLICY)
            if amount(new) != amount(old):
                raise ValueError(f"{m}: operating payable changed")
            if amount(old) is not None:
                old.update(components=new["components"], missing_components=new["missing_components"])
        for k in ["total_liabilities", "liabilities_equity"]:
            old = bs[k]["values"][m]
            new = combine([(c["id"], c["sign"], bs[c["id"]]["values"][m]) for c in bs[k]["components"]])
            if amount(new) != amount(old) + amount(line["values"][m]):
                raise ValueError(f"{m}: unexpected change in {k}")
            bs[k]["values"][m] = dict(old, **new)
    for k in [line["id"], "payables", "total_liabilities", "liabilities_equity"]:
        bs[k]["total"] = deepcopy(bs[k]["values"][m])


def stage(base, views, transform, description):
    root = approved.ROOT
    if approved.release_pointer(root)[0]["release"] != base:
        raise ValueError("Review updated inputs before restaging")
    entries = {(m["prime"], m["view"]): (m, b) for m, b in retained_statements(root, approved.SCOPES)}
    reports = [approved.validate_statement(*entries["spark", v][::-1]) for v in views]
    with localcontext() as ctx:
        ctx.prec = 100
        transform(*reports)
    for view, report in zip(views, reports, strict=True):
        meta, _ = entries["spark", view]
        report.pop("report_hash")
        report["report_hash"] = digest(report)
        rev, data = candidates.project(report, "spark", 2026, view, date.fromisoformat(meta["as_of"]))
        entries["spark", view] = (dict(meta, revision=rev), gzip.decompress(data))
    write_release(root, list(entries.values()), description, "HEAD")


if __name__ == "__main__":
    stage(BASE, ["cash-flow", "balance-sheet"], amend, "Spark D-255 partner payable and settlement")
