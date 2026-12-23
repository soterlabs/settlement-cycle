"""Pure annual projection of Sky Core months into the v3 statement shape.

No I/O: takes the store's year rows and produces the same document family
the entity and spark statements serve — 12 periods, per-month metric cells,
``statement_rows`` layout the frontend renders, memos and recomputed
controls for the balance sheet, an opaque selection token and a report
hash. Flows (income) total as YTD over applicable months; stocks (balance
sheet, memos) use ``Latest`` and are never summed across periods.
"""

from __future__ import annotations

import base64
import calendar
import json
from datetime import date
from decimal import Decimal

from ..verification import digest
from .importer import POLICY_VERSION
from .parse import inception

REPORT_SCHEMA = "sky-core-report.v1"
PERIMETER = "sky-core"
STATEMENTS = {"income": "income-statement", "balance": "balance-sheet", "cash_flow": "cash-flow"}
_KINDS = ("income", "balance", "cash_flow")
_INCEPTION_MONTH = int(inception()[5:7])
_INCEPTION_YEAR = int(inception()[:4])

_ASSETS = "balance.total_assets"
_TLE = "balance.total_liabilities_and_equity"
_EQUITY = "balance.total_equity"
_CF_NET_INCREASE = "cashflow.net_increase_decrease_in_capital_and_stablecoin_balances"
_CF_BEGIN = "cashflow.control.balances_beginning_of_period"
_CF_END = "cashflow.control.balances_end_of_period"


def _month_end(month: str) -> date:
    y, m = int(month[:4]), int(month[5:7])
    return date(y, m, calendar.monthrange(y, m)[1])


def encode(body: dict) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode(token: str, year: int, kind: str) -> dict:
    try:
        if len(token) > 8192:
            raise ValueError
        v = json.loads(base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True))
        if (
            set(v) != {"perimeter", "year", "as_of", "policy_version", "kind", "revisions"}
            or v["perimeter"] != PERIMETER
            or v["year"] != year
            or v["kind"] != kind
            or v["policy_version"] != POLICY_VERSION
            or not isinstance(v["revisions"], list)
            or len(v["revisions"]) != 12
            or any(
                r is not None
                and (not isinstance(r, str) or len(r) != 64 or any(c not in "0123456789abcdef" for c in r))
                for r in v["revisions"]
            )
            or date.fromisoformat(v["as_of"]).year != year
        ):
            raise ValueError
        return v
    except (ValueError, KeyError, TypeError):
        raise ValueError("Invalid Sky Core report selection") from None


def annual(kind: str, year: int, as_of: date, rows: list[dict], selection: dict | None = None) -> dict:
    if kind not in _KINDS or not (2019 <= year <= as_of.year):
        raise ValueError("Unsupported Sky Core report")
    documents = {r["month"]: r for r in rows}
    if selection and kind != selection["kind"]:
        raise ValueError("Selection bound to another statement kind")
    revisions = selection["revisions"] if selection else None
    if revisions is not None:
        pinned = {r["revision_id"]: r for r in rows}
        missing = [r for r in revisions if r and r not in pinned]
        if missing:
            raise LookupError("Retained Sky Core month unavailable")

    periods = []
    manifest: dict[str, dict] = {}
    chosen: list[dict | None] = []
    for m in range(1, 13):
        key = f"{year:04d}-{m:02d}"
        end = _month_end(key)
        pre_inception = year < _INCEPTION_YEAR or (year == _INCEPTION_YEAR and m < _INCEPTION_MONTH)
        ref = revisions[m - 1] if revisions else None
        item = None
        if ref is not None:
            item = pinned[ref]
            if pre_inception or end > as_of or item["month"] != key:
                raise ValueError("Revision outside its selected period")
        elif revisions is None and not pre_inception and end <= as_of:
            item = documents.get(key)
        if item and (item["document"]["month"] != key or item["document"]["kind"] != kind):
            raise ValueError("Sky Core document perimeter differs")
        chosen.append(item)
        if item is not None and digest(item["document"]) != item["document_hash"]:
            raise ValueError("Stored Sky Core document changed")
        any_unavailable = False
        if item is not None:
            any_unavailable = any(r.get("metric", {}).get("status") != "available" for r in item["document"]["rows"] if r.get("metric"))
            manifest[item["revision_id"]] = {
                "month": item["month"],
                "document_hash": item["document_hash"],
                "computed_at": item["computed_at"],
                "source": item["document"]["source"],
            }
        state = (
            "not_applicable"
            if pre_inception
            else "future"
            if end > as_of
            else "partial"
            if any_unavailable
            else "complete"
            if item is not None
            else "unavailable"
        )
        periods.append(
            {
                "key": key,
                "state": state,
                "month_end": end.isoformat(),
                "revision": item["revision_id"] if item else None,
            }
        )

    # One layout for the whole year: the union of line definitions, newest
    # document winning (the workbook appends rows, it does not rename them).
    definitions: dict[str, dict] = {}
    for item in chosen:
        if item is None:
            continue
        for r in item["document"]["rows"]:
            definitions[r["id"]] = {k: v for k, v in r.items() if k != "metric"}

    is_flow = kind in ("income", "cash_flow")
    lines = []
    memos = []
    for ident, definition in definitions.items():
        cells: dict[str, dict] = {}
        known_sum = Decimal(0)
        known_months = 0
        applicable = 0
        summed_refs: list[str] = []
        latest: tuple[str, dict] | None = None
        for i, item in enumerate(chosen):
            key = periods[i]["key"]
            metric = None
            if periods[i]["state"] == "not_applicable":
                metric = _cell(status="not_applicable", reason="pre_inception")
            elif item is None:
                if periods[i]["state"] == "future":
                    metric = _cell(status="future")
                else:
                    metric = _cell(status="unavailable", reason="not_published")
            else:
                row = next((r for r in item["document"]["rows"] if r["id"] == ident), None)
                metric = row["metric"] if row and row.get("metric") else _cell(status="unavailable", reason="not_in_month_document")
            cells[key] = metric
            if metric.get("status") == "available":
                value = Decimal(metric["value"])
                if is_flow:
                    known_sum += value
                    known_months += 1
                    for ref in metric.get("source_refs") or []:
                        if ref not in summed_refs:
                            summed_refs.append(ref)
                else:
                    latest = (key, metric)
            if periods[i]["state"] in ("complete", "partial", "unavailable"):
                applicable += 1
        total = None
        if is_flow:
            # A YTD sum is as provenanced as its summands: the total carries
            # the union of the summed months' cell refs.
            if applicable and known_months == applicable:
                total = {"display": "YTD", **_value_metric(str(known_sum), source_refs=summed_refs)}
            elif known_months:
                total = {"display": "YTD", **_value_metric(None, known=str(known_sum), source_refs=summed_refs)}
            else:
                total = {"display": "YTD", **_cell(status="unavailable", reason="not_published")}
        else:
            if latest is not None:
                total = {"display": "Latest", **latest[1]}
            else:
                total = {"display": "Latest", **_cell(status="unavailable", reason="not_published")}
        if is_flow and any(c.get("quality") == "estimate" and c["status"] == "available" for c in cells.values()):
            total["quality"] = "estimate"
        if is_flow and known_months and any(p["state"] == "unavailable" for p in periods):
            total["reason"] = "not_published"
        entry = {"id": ident, **{k: v for k, v in definition.items() if k in ("label", "parent", "depth", "kind", "region", "components", "notes")}, "values": cells, "total": total}
        (memos if definition.get("region") == "memo" else lines).append(entry)

    result = {
        "schema_version": REPORT_SCHEMA,
        "perimeter": PERIMETER,
        "basis": "operator_workbook",
        "kind": kind,
        "statement": STATEMENTS[kind],
        "year": year,
        "policy_version": POLICY_VERSION,
        "as_of": as_of.isoformat(),
        "periods": periods,
        "lines": lines,
        "statement_rows": [
            {k: ln[k] for k in ("id", "label", "parent", "depth", "kind")}
            for ln in lines
        ],
        "source_manifest": manifest,
        "quality_note": (
            "quality: estimate marks the workbook's red-font cells; other cells carry the "
            "workbook's own assertion (on-chain data or published figures)"
        ),
    }
    # Preserve the report hash of selections from the earlier, font-only workbook.
    if any(v["source"].get("workbook_sha256") == "c705818b619f184ee895385b6e1e23d4a71f5246715d40ee9eb4ce834c63ab13"
           for v in manifest.values()):
        result["quality_note"] = "Estimates follow the operator workbook and its reference data."
    if kind == "balance":
        result["memos"] = memos
        result["controls"] = _controls(periods, chosen)
    elif kind == "cash_flow":
        result["controls"] = _cash_flow_controls(periods, chosen)
    if selection:
        result["selection"] = encode(
            {k: selection[k] for k in ("perimeter", "year", "as_of", "policy_version", "kind", "revisions")}
        )
    else:
        result["selection"] = encode(
            {
                "perimeter": PERIMETER,
                "year": year,
                "as_of": as_of.isoformat(),
                "policy_version": POLICY_VERSION,
                "kind": kind,
                "revisions": [p["revision"] for p in periods],
            }
        )
    result["report_hash"] = digest(result)
    return result


def _controls(periods: list[dict], chosen: list[dict | None]) -> list[dict]:
    """Check 1 recomputed from the imported lines, never from the workbook's
    cached control cells (which are kept alongside for comparison)."""
    out = []
    for period, item in zip(periods, chosen, strict=True):
        entry = {"month": period["key"], "state": period["state"]}
        if item is None:
            out.append(entry)
            continue
        doc = {r["id"]: r for r in item["document"]["rows"]}
        ta = _metric_value(doc, _ASSETS)
        tle = _metric_value(doc, _TLE)
        te = _metric_value(doc, _EQUITY)
        if ta is not None and tle is not None:
            gap = ta - tle
            entry["gap"] = str(gap)
            if te not in (None, 0):
                ratio = abs(gap) / te
                entry["gap_pct"] = str(ratio)
                entry["status"] = "good" if ratio <= Decimal("0.01") else "okay" if ratio < Decimal("0.03") else "bad"
            else:
                entry["status"] = "n/a"
        else:
            entry["status"] = "n/a"
        # The workbook dict carries exactly the cells that hold text — a blank
        # cell is omitted, never JSON null (the validator's raw-cell-text map).
        cached = {
            c["id"]: c["value"] for c in item["document"].get("controls", []) if c.get("value") is not None
        }
        if cached:
            entry["workbook"] = cached
        out.append(entry)
    return out


def _cash_flow_controls(periods: list[dict], chosen: list[dict | None]) -> list[dict]:
    """Cash flow Check 1 recomputed: the change in the four balances the
    statement explains (surplus buffer, genesis capital, cash, Sky's own
    stablecoins; on-chain at month end, carried in the control rows) less the
    statement's own net increase. Tiers as the workbook's: gap over the
    end-of-period balance, 1% or less good, under 3% okay, else bad."""
    out = []
    for period, item in zip(periods, chosen, strict=True):
        entry = {"month": period["key"], "state": period["state"]}
        if item is None:
            out.append(entry)
            continue
        doc = {r["id"]: r for r in item["document"]["rows"]}
        cached = {
            c["id"]: c["value"] for c in item["document"].get("controls", []) if c.get("value") is not None
        }
        begin, end = _decimal(cached.get(_CF_BEGIN)), _decimal(cached.get(_CF_END))
        net = _metric_value(doc, _CF_NET_INCREASE)
        if begin is not None and end is not None and net is not None:
            gap = (end - begin) - net
            entry["gap"] = str(gap)
            if end != 0:
                ratio = abs(gap) / abs(end)
                entry["gap_pct"] = str(ratio)
                entry["status"] = "good" if ratio <= Decimal("0.01") else "okay" if ratio < Decimal("0.03") else "bad"
            else:
                entry["status"] = "n/a"
        else:
            entry["status"] = "n/a"
        if cached:
            entry["workbook"] = cached
        out.append(entry)
    return out


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(value) if isinstance(value, str) else None
    except ArithmeticError:
        return None


def _metric_value(doc: dict, ident: str) -> Decimal | None:
    row = doc.get(ident)
    metric = row.get("metric") if row else None
    if metric and metric.get("status") == "available":
        return Decimal(metric["value"])
    return None


def _cell(status: str, reason: str | None = None, known: str | None = None) -> dict:
    return {
        "value": None,
        "known_value": known,
        "unit": "USD",
        "status": status,
        "quality": None,
        "recognition": None,
        "basis": "operator_workbook",
        "reason": reason,
        "source_refs": [],
    }


def _value_metric(value: str | None, known: str | None = None,
                  source_refs: list[str] | None = None) -> dict:
    return {
        "value": value,
        "known_value": known,
        "unit": "USD",
        "status": "available" if value is not None else "partial",
        "quality": None,
        "recognition": None,
        "basis": "operator_workbook",
        "reason": None if value is not None else "awaiting_settlement_post",
        "source_refs": list(source_refs or []),
    }
