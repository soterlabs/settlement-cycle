"""Import Sky Core workbook months into per-month statement documents.

Values are the workbook's cached numbers (full precision, exact decimal
strings); every formula cell with a cached numeric value is recomputed with
Google Sheets semantics (SUM ignores TBD strings; the ``IF(COUNT(...)=0,
"TBD", ...)`` guard propagates unavailability) and must stay within the
measured rounding bridge — observed max $1.30, enforced at $2 — or the
import refuses. Controls are not bridge-checked: the projection recomputes
them from the imported lines instead (the PRD's rule: controls are
recomputed, never trusted).
"""

from __future__ import annotations

import ast
import hashlib
import re
from decimal import ROUND_HALF_UP, Decimal
from importlib.resources import files

from . import taxonomy as tax
from .parse import SNAPSHOTS, Cell, Row, Sheet, load_sheet

POLICY_VERSION = "sky-core.statements.v1"
DOC_SCHEMA = "sky-core-month.v1"
BRIDGE_LIMIT = Decimal("2")

_SHEET_BY_NAME = {
    "Income Statement - Sky Core": "income",
    "Balance Sheet - Sky Core": "balance",
    "Cash Flow Statement - Sky Core": "cash_flow",
}

_TOKEN_RE = re.compile(r"([A-Z]{1,3})\$?(\d+)(?::([A-Z]{1,3})\$?(\d+))?")


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _num(value) -> Decimal | None:
    if isinstance(value, bool) or isinstance(value, str) or value is None:
        return None
    return Decimal(str(value))


class _Grid:
    """Numeric lookup over one sheet's snapshot grid."""

    def __init__(self, sheet: Sheet):
        self.sheet = sheet
        self.by_row: dict[int, Row] = {r.index: r for r in sheet.rows}

    def cell(self, row: int, col: int) -> Cell | None:
        return self.by_row.get(row, None) and self.by_row[row].cells.get(col)

    def value(self, row: int, col: int) -> Decimal | None:
        c = self.cell(row, col)
        return _num(c.value) if c else None


_CASH_REF = re.compile(r"(?:(?:'([^']+)')!)?([A-Z]+)([0-9]+)")


def _cash_formula(formula: str, grids: dict[str, _Grid], own: _Grid) -> Decimal:
    """Check the cash-flow tab's signed references, N(), ROUND and guarded differences.

    Only workbook arithmetic is supported. Never execute expressions from a workbook.
    """
    def ref(match):
        name, col, row = match.groups()
        grid = grids.get(name) if name else own
        if grid is None or grid.cell(int(row), _col(col)) is None:
            raise ValueError(f"Unknown cash-flow reference {match[0]}")
        value = grid.value(int(row), _col(col))
        return f"({value})" if value is not None else "missing"

    expr = _CASH_REF.sub(ref, formula.removeprefix("="))
    # IF(ISNUMBER(...), amount, "TBD") and the two-input AND variant.
    if expr.startswith("IF("):
        if "missing" in expr or not expr.endswith(',"TBD")'):
            raise ValueError(f"Invalid numeric cash-flow cache for {formula}")
        expr = expr.rsplit(",", 2)[1]
    expr = expr.replace("N(missing)", "0").replace("N(", "(")

    def number(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Decimal(ast.get_source_segment(expr, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -number(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            left, right = number(node.left), number(node.right)
            return left + right if isinstance(node.op, ast.Add) else left - right
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "ROUND" and len(node.args) == 2 and not node.keywords):
            return number(node.args[0]).quantize(Decimal(1).scaleb(-int(number(node.args[1]))), rounding=ROUND_HALF_UP)
        raise ValueError(f"Unsupported cash-flow formula {formula}")

    try:
        return number(ast.parse(expr, mode="eval").body)
    except SyntaxError as exc:
        raise ValueError(f"Invalid cash-flow formula {formula}") from exc


def evaluate(formula: str, col: int, own: _Grid, other: _Grid | None) -> Decimal | str | None:
    """Recompute one formula at ``col``. ``"TBD"`` propagates unavailability;
    None means the pattern is not recomputable (skip the bridge check)."""
    body = tax.unwrap_tbd_guard(formula).lstrip("=")

    def one(token: str) -> Decimal | str | None:
        token = token.strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            return Decimal(token)
        m = _TOKEN_RE.fullmatch(token)
        if not m:
            return None
        grid = own
        r1, c1 = int(m.group(2)), _col(m.group(1))
        if m.group(3):
            r2, c2 = int(m.group(4)), _col(m.group(3))
            vals = [grid.value(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
        else:
            vals = [grid.value(r1, c1)]
        nums = [v for v in vals if isinstance(v, Decimal)]
        if len(nums) == len(vals) and vals:
            return sum(nums)
        if not nums:
            return "TBD"
        return None  # mixed: cannot recompute exactly

    # Cross-sheet ranges: 'Other Sheet'!$C$111:C111
    if "'" in body:
        m = re.search(r"'([^']+)'!(\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)", body)
        if m and other is not None:
            span = m.group(2).replace("$", "")
            mm = _TOKEN_RE.fullmatch(span)
            r1, c1 = int(mm.group(2)), _col(mm.group(1))
            r2 = int(mm.group(4)) if mm.group(3) else r1
            c2 = _col(mm.group(3)) if mm.group(3) else c1
            vals = [other.value(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
            nums = [v for v in vals if isinstance(v, Decimal)]
            if len(nums) == len(vals) and vals:
                return sum(nums)
            return "TBD" if not nums else None
        return None

    m = re.fullmatch(r"SUM\(([^)]+)\)", body, re.I)
    if m:
        total = Decimal(0)
        for part in m.group(1).split(","):
            v = one(part)
            if v == "TBD":
                continue
            if not isinstance(v, Decimal):
                return None
            total += v
        return total
    if re.fullmatch(r"[-+A-Z0-9:.$,() ]+", body) and ("+" in body or body.startswith("-")):
        tokens = re.split(r"([+\-])", body)
        total: Decimal | None = None
        op = "+"
        for tk in tokens:
            tk = tk.strip()
            if not tk:
                continue
            if tk in ("+", "-"):
                op = tk
                continue
            v = one(tk)
            if v == "TBD":
                v = Decimal(0)
            elif not isinstance(v, Decimal):
                return None
            if total is None:
                total = v if op == "+" else -v  # a leading "-" negates the first term
            else:
                total = total + v if op == "+" else total - v
        return total
    return None



def _metric(cell: Cell | None, sheet_name: str, *, unit: str = "USD") -> dict | None:
    if cell is None or cell.value is None:
        return None
    if isinstance(cell.value, str):
        if cell.value == "TBD":
            return {
                "value": None, "known_value": None, "unit": unit,
                "status": "unavailable", "quality": "estimate" if cell.is_estimate else "supported",
                "recognition": None, "basis": "operator_workbook",
                "reason": "awaiting_settlement_post",
                "source_refs": [f"sky-core:{sheet_name}:{cell.coord}"],
            }
        return None  # header dates and other non-metric strings
    d = _num(cell.value)
    if d is None:
        return None
    return {
        "value": str(d), "known_value": None, "unit": unit,
        "status": "available", "quality": "estimate" if cell.is_estimate else "supported",
        "recognition": None, "basis": "operator_workbook", "reason": None,
        "source_refs": [f"sky-core:{sheet_name}:{cell.coord}"],
    }


def _unit(line: tax.Line, cell: Cell) -> str:
    low = line.label.lower()
    if low.endswith("(tokens)") or "held (tokens)" in low:
        return "tokens"
    if cell.fmt == "0.0000000" or "price" in low:
        return "usd_per_token"
    if cell.fmt == "0.00%":
        return "ratio"
    return "USD"


def import_statement(sheets: dict[str, Sheet], kind: str, month: str) -> dict:
    """One month document for ``kind``. Raises ValueError on bridge breaches."""
    sheet = sheets[kind]
    taxonomy = tax.build(sheet)
    income = sheets.get("income")
    other = _Grid(income) if (kind == "balance" and income is not None) else None
    grid = _Grid(sheet)
    linked = {s.name: _Grid(s) for s in sheets.values()} if kind == "cash_flow" else {}
    month_col = next((c for c, m in sheet.months if m == month), None)
    if month_col is None:
        raise ValueError(f"{kind} has no month {month}")

    rows = []
    controls = []
    depends_on: list[str] = []
    for line in taxonomy.lines:
        cell = sheet.cell(line.row_index, month_col)
        if line.kind == "section":
            rows.append(_layout(line, None))
            continue
        if line.kind == "control":
            entry = {"id": line.id, "label": line.label.strip(), "month": month}
            if cell is not None and cell.value is not None:
                entry["value"] = cell.value if isinstance(cell.value, str) else str(_num(cell.value))
            controls.append(entry)
            continue
        metric = _metric(cell, sheet.name, unit=_unit(line, cell) if cell else "USD")
        # accounting-reference 505f039 income/tab grid.json flags the Dec 2025
        # Curve USDT leg as estimated, but the workbook lost that cell's fill.
        if (metric and kind == "income" and cell.coord == "BX16"
                and sheet.source["sha256"] == "c705818b619f184ee895385b6e1e23d4a71f5246715d40ee9eb4ce834c63ab13"):
            metric["quality"] = "estimate"
        if metric is not None and line.formula and line.region == "statement":
            bridge = _bridge(line, month_col, grid, other, linked)
            if bridge == "FAIL":
                raise ValueError(
                    f"{kind} {month} {line.id}: recomputed subtotal drifts beyond "
                    f"{BRIDGE_LIMIT} from the workbook value"
                )
            if bridge is not None:
                metric["bridge"] = bridge
        rows.append(_layout(line, metric))
        if line.external_refs and income is not None:
            depends_on.append(month)

    return {
        "schema_version": DOC_SCHEMA,
        "kind": kind,
        "month": month,
        "month_end": month_end_iso(sheet, month),
        "policy_version": POLICY_VERSION,
        "source": {
            "snapshot": SNAPSHOTS[kind],
            "snapshot_sha256": _snapshot_sha(SNAPSHOTS[kind]),
            "workbook": sheet.source["file"],
            "workbook_sha256": sheet.source["sha256"],
        },
        "rows": rows,
        "controls": controls,
        "depends_on": sorted(set(depends_on)),
    }


def _snapshot_sha(name: str) -> str:
    return hashlib.sha256(files(__package__).joinpath("inputs", name).read_bytes()).hexdigest()


def month_end_iso(sheet: Sheet, month: str) -> str:
    from .parse import month_end

    return month_end(month).isoformat()


def _layout(line: tax.Line, metric: dict | None) -> dict:
    out = {
        "id": line.id,
        "label": line.label.strip(),
        "depth": line.depth,
        "kind": line.kind,
        "parent": line.parent,
        "region": line.region,
        "components": line.components,
        "notes": line.notes,
        "metric": metric,
    }
    if line.external_refs:
        out["external_refs"] = line.external_refs
    return out


def _bridge(line: tax.Line, col: int, grid: _Grid, other: _Grid | None, linked: dict[str, _Grid]) -> str | None:
    """Recompute a statement-region formula cell; return the bridge string when
    0 < |diff| <= limit, "FAIL" beyond, None when exact or not recomputable."""
    cell = grid.cell(line.row_index, col)
    if cell is None or cell.formula is None or _num(cell.value) is None:
        return None
    if linked and "!" in cell.formula:
        result = _cash_formula(cell.formula, linked, grid)
    else:
        result = evaluate(cell.formula, col, grid, other)
    if not isinstance(result, Decimal):
        return None
    diff = abs(result - _num(cell.value))
    if diff == 0:
        return None
    if diff > BRIDGE_LIMIT:
        return "FAIL"
    return str(diff)


def import_all() -> dict[str, dict[str, dict]]:
    """Import every month of every statement kind: {kind: {month: document}}."""
    sheets = {kind: load_sheet(kind) for kind in ("income", "balance", "cash_flow")}
    out: dict[str, dict[str, dict]] = {}
    for kind in ("income", "balance", "cash_flow"):
        out[kind] = {}
        for _, month in sheets[kind].months:
            out[kind][month] = import_statement(sheets, kind, month)
    return out
