"""Restage one retained historical prime without changing any other prime or MSC."""

import gzip
import json
from datetime import date
from decimal import Decimal as D
from decimal import localcontext

from scripts import stage_sheet_december_decisions as st
from scripts.dec_entity_control import ROOT, run


# The reviewed predecessor for each December amendment. Compare only this
# prime so unrelated releases can advance independently.
ENTITY_PREDECESSOR = "c916bc63601c645a916bdd5a3011a8c2450b5739771e89c08d3e91f2d95d44be"


def stage_prime(prime, baseline, amend, base, *, replay_from=None):
    """Amend one prime's statements and stage them in a new release.

    A replay rebuilds from the baseline but may replace only the reviewed
    predecessor's views. Reproducing the current views is always a no-op.
    """
    root = st.approved.ROOT
    entries = list(st.retained_statements(root, st.approved.SCOPES))
    pinned = {
        m["view"]: m
        for m in st.approved.release_manifest(root, baseline)["statements"]
        if m["prime"] == prime
    }
    current = {m["view"]: m["revision"] for m, _ in entries if m["prime"] == prime}
    if replay_from is not None:
        docs = {
            view: st.approved.validate_statement(
                (root / "statements" / f"{m['revision']}.json").read_bytes(), m
            )
            for view, m in pinned.items()
        }
    else:
        if current != {view: m["revision"] for view, m in pinned.items()}:
            raise ValueError("Recheck changed prime inputs before applying historical amendments")
        docs = {
            m["view"]: st.approved.validate_statement(body, m)
            for m, body in entries
            if m["prime"] == prime
        }
    with localcontext() as ctx:
        ctx.prec = 100
        amend(docs)
    updated = []
    for meta, body in entries:
        if meta["prime"] == prime:
            report = docs[meta["view"]]
            st.statement_layout.rehash(report)
            rev, blob = st.candidates.project(
                report, prime, meta["year"], meta["view"], date.fromisoformat(meta["as_of"])
            )
            body = gzip.decompress(blob)
            meta = dict(meta, revision=rev)
        updated.append((meta, body))
    if replay_from is not None:
        rebuilt = {m["view"]: m["revision"] for m, _ in updated if m["prime"] == prime}
        if current == rebuilt:
            return
        expected = {
            m["view"]: m["revision"]
            for m in st.approved.release_manifest(root, replay_from)["statements"]
            if m["prime"] == prime
        }
        if current != expected:
            raise ValueError(f"Recheck changed {prime} statements before replaying historical amendments")
    st.write_release(
        root,
        updated,
        f"{prime} | 2026 closes through November | accounting-reference 3f86bfc5 and reviewed evidence",
        base,
    )


def number(cell):
    v = cell["value"] if cell["value"] is not None else cell["known_value"]
    return D(v) if v is not None else None


def entity_amend(prime, calculate, details, extra=None, prepare=None, output=ROOT):
    """The amendment an entity script makes to its prime's baseline statements.

    ``prepare(docs)`` runs first, for rows the script adds; ``details`` then runs once a month.
    """
    data = json.loads((ROOT / f"dec_{prime}_evidence.json").read_text(), parse_float=D)
    rows = run(prime, calculate, output)
    source = data["reference"] + " and scripts/dec_" + prime + "_evidence.json"

    def amend(docs):
        if prepare:
            prepare(docs)
        lines = {v: st.by_id(r) for v, r in docs.items()}
        for row in rows:
            m = row["month"]

            def adjust(view, key, delta, *, replace=False, estimate=False, m=m):
                line = lines[view][key]
                cell = line["values"][m]
                old = number(cell)
                if replace:
                    delta = delta - (old or D(0))
                if not delta and (not replace or old is not None):
                    return
                if old is None:
                    if not replace:
                        raise ValueError((view, key, m))
                    cell.update(
                        value="0",
                        known_value=None,
                        status="available",
                        reason=None,
                        basis="reviewed_historical_evidence",
                    )
                line["values"][m] = st.shift(cell, delta, source)
                if estimate:
                    line["values"][m]["quality"] = "estimate"
                total = line.get("total")
                if (
                    total
                    and line.get("aggregation") not in ("last", "first")
                    and m <= (docs[view].get("totals_through") or "2026-12")
                ):
                    line["total"] = st.shift(total, delta, source)
                    if estimate:
                        line["total"]["quality"] = "estimate"

            def bs(*args, **kw):
                adjust("balance-sheet", *args, **kw)

            def cf(*args, **kw):
                adjust("cash-flow", *args, **kw)

            def inc(*args, **kw):
                adjust("income", *args, **kw)

            details(row, m, bs, cf, inc, data, lines)
            for k, change in [
                ("assets.total", "asset"),
                ("liabilities.total", "liability"),
                ("equity.total", "equity"),
            ]:
                bs(k, row[change + " change"])
            bs("liabilities_equity.total", row["liability change"] + row["equity change"])
            bs("balance-gap", row["asset change"] - row["liability change"] - row["equity change"])
            cf("net-operating", row["operating change"])
            cf("net-investing", row["investing change"])
            net = row["investing change"] + row["operating change"]
            for k in ("net-cash-change", "closing-cash"):
                cf(k, net)
            for k in ("unclassified-net", "reconciliation-gap"):
                cf(k, -net)
            for v, k, check in [
                ("balance-sheet", "balance-gap", "local BS"),
                ("cash-flow", "reconciliation-gap", "local CF"),
            ]:
                if abs(number(lines[v][k]["values"][m]) - row[check]) > D("0.00001"):
                    raise ValueError((m, k))

        if extra:
            extra(docs["income"], {r["month"]: r for r in rows})

    return amend, data


def entity(prime, calculate, details, base, extra=None, prepare=None):
    """Stage an entity script's amendment, replayed from its baseline release."""
    amend, data = entity_amend(prime, calculate, details, extra, prepare)
    stage_prime(prime, data["release"], amend, base, replay_from=ENTITY_PREDECESSOR)
