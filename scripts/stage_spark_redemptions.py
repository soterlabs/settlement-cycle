"""Reclassify only witnessed cash receipts in the retained Spark statement (D-272)."""

import json
from decimal import Decimal
from pathlib import Path

from scripts.stage_spark_partner import resum, stage
from settle.revenue.cash_flow.accounting_bridge import net_staking_receipt
from settle.revenue.cash_flow.model import CHILDREN, amount, total
from settle.revenue.verification import digest

BASE = "2e51877207b810eaf5700c49a854e9911d72a3ca9792c2f778cbe9b7cf19d6a9"
EVIDENCE = Path("reconciliation/spark-2026/redemption-reclass.json")


def evidence(revision, entries):
    """Summarize reporting_cash_flow_publications.evidence for a selected revision."""
    receipts = [e for e in entries if e["line_id"] == "external-receipts"]
    vaults = [e for e in receipts if e["id"].endswith(":vault-interest")]
    if any(not e.get("principal_evidence") for e in vaults):
        raise ValueError("Missing redemption principal evidence")
    return dict(revision=revision, events=len(vaults),
                vault_usd=str(sum(Decimal(e["amount_usd"]) for e in vaults)),
                vault_digest=digest(sorted(vaults, key=lambda e: e["id"])),
                staking=[e for e in receipts if "LSSKY" in (e.get("reason") or "")])


def amend(report):
    data = json.loads(EVIDENCE.read_text())
    rows = {r["id"]: r for r in report["lines"]}
    changed = ["external-receipts", "allocation-changes", "earned-not-received",
               "receivables", "net-operating", "net-investing"]
    for period in report["periods"]:
        m = period["key"]
        ev = data[m]
        if ev["revision"] != period["revision"]:
            raise ValueError(f"{m}: cash evidence revision mismatch")
        metrics = {k: row["values"][m] for k, row in rows.items()}
        before = amount(metrics["net-operating"]) + amount(metrics["net-investing"])
        for key, sign in [("allocation-changes", 1), ("external-receipts", -1)]:
            cell = metrics[key]
            field = "known_value" if cell["value"] is None else "value"
            cell[field] = str(amount(cell) + sign * Decimal(ev["vault_usd"]))
            cell["source_paths"].append(f"{EVIDENCE}#{m}")
            if "event_count" in cell:
                cell["event_count"] += sign * ev["events"]
        net_staking_receipt(metrics, {"entries": ev["staking"]})
        if amount(metrics["external-receipts"]) != 0:
            raise ValueError(f"{m}: unmatched receipts require review")
        for parent in ["receivables", "net-operating", "net-investing"]:
            metrics[parent] = total([(k, 1, metrics[k]) for k in CHILDREN[parent] if k in metrics])
        if amount(metrics["net-operating"]) + amount(metrics["net-investing"]) != before:
            raise ValueError(f"{m}: cash changed")
        for k in changed:
            metrics[k]["source_ref"] = period["revision"]
            rows[k]["values"][m] = metrics[k]
    resum(rows, changed)


if __name__ == "__main__":
    stage(BASE, ["cash-flow"], amend, "Spark D-272 vault redemptions in net change in allocations")
