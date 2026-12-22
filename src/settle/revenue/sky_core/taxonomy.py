"""Sky Core statement taxonomy: stable line IDs, kinds, and composition.

The layout (rows, depth, sections) comes from the snapshot grid; the
composition (which rows sum into which subtotal) comes from the workbook's
own formulas — parsed, never hand-mapped, so the operator adding a row
cannot desynchronise the taxonomy. A formula's in-sheet references become
``components`` only when they resolve to other statement rows; references
into the memo/control regions (a statement row pulling from a memo row) keep
the row a leaf. Cross-sheet formulas (the balance sheet's ``Retained
earnings`` summing the income statement's ``Net income``) are recorded as
``external_refs`` and resolved by the importer, which loads both sheets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .parse import Row, Sheet

KINDS = ("section", "leaf", "subtotal", "total", "of_which", "memo", "control")

STATEMENT_PREFIX = {"income": "income", "balance": "balance", "cash_flow": "cashflow"}

_REF_RE = re.compile(r"([A-Z]{1,3})\$?(\d+)")
_SHEET_QUALIFIER = re.compile(r"'[^']+'!")
_MEMO_MARKER = "not part of the balance sheet"
_CONTROL_MARKER = "Check 1"
_TOTAL_LABELS = {"net income"}
_TITLE_ROWS = (1, 2)


def slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    return s or "row"


def formula_refs(formula: str) -> tuple[list[int], list[dict]]:
    """Row numbers referenced in-sheet, and cross-sheet references.

    A quoted sheet qualifier ('Income Statement - Sky Core'!$C$111:C111)
    scopes the whole following range to that other sheet: those rows are
    external, not components of this one.
    """
    body = formula.lstrip("=")
    external: list[dict] = []
    while True:
        m = _SHEET_QUALIFIER.search(body)
        if not m:
            break
        rest = body[m.end():]
        rng = re.match(r"\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?", rest)
        span = rng.group(0) if rng else ""
        sheet = body[m.start():m.end() - 1].strip("'")
        if span:
            rows = sorted({int(x) for x in re.findall(r"\d+", span)})
            external.append({"sheet": sheet, "span": span, "rows": rows})
        body = body[: m.start()] + " " + body[m.end() + len(span):]
    local = sorted({int(m.group(2)) for m in _REF_RE.finditer(body)})
    return local, external


def unwrap_tbd_guard(formula: str) -> str:
    """``=IF(COUNT(C70:C74)=0,"TBD",SUM(C70:C74))`` → ``=SUM(C70:C74)``."""
    m = re.fullmatch(
        r'IF\(COUNT\(([A-Z]{1,3}\$?\d+:[A-Z]{1,3}\$?\d+)\)=0,"TBD",SUM\(\1\)\)',
        formula.lstrip("="),
        re.I,
    )
    return f"=SUM({m.group(1)})" if m else formula


@dataclass
class Line:
    id: str
    label: str
    row_index: int
    depth: int
    kind: str
    parent: str | None
    region: str
    components: list[str] = field(default_factory=list)
    external_refs: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    formula: str | None = None


@dataclass
class Taxonomy:
    kind: str
    lines: list[Line]
    by_row: dict[int, Line]
    duplicate_ids: list[str]

    def statement_rows(self) -> list[dict]:
        return [
            {
                "id": ln.id,
                "label": ln.label.strip(),
                "parent": ln.parent,
                "depth": ln.depth,
                "kind": ln.kind,
            }
            for ln in self.lines
        ]


def build(sheet: Sheet) -> Taxonomy:
    """Walk the sheet once: classify regions, parents, components, IDs."""
    lines: list[Line] = []
    region = "statement"
    stack: list[Line] = []
    used: dict[str, int] = {}
    duplicates: list[str] = []
    pending: list[tuple[Line, list[int], str | None]] = []
    last_figure_row = max((r.index for r in sheet.rows if _has_figures(r)), default=0)

    for row in sheet.rows:
        if row.index in _TITLE_ROWS or not row.label.strip():
            continue  # banner, title, spacer rows
        if row.index > last_figure_row or _is_text_only(row):
            # Explanatory text on the tab (the cash flow's "What counts as
            # cash" table): headings after the last figure, and rows whose
            # month columns hold only words. Not statement lines.
            continue
        trimmed = row.label.strip()
        data_cols = {c for c in row.cells if c >= 3}
        is_section = not row.has_data and not any(row.cells[c].formula for c in data_cols)
        if is_section:
            if trimmed.startswith(_CONTROL_MARKER):
                region = "control"
            elif _MEMO_MARKER in trimmed.lower():
                region = "memo"
            elif region != "control":
                # Sub-headings inside a Check 1 block (the cash flow's "From
                # balances" / "From the cash flow statement") stay controls.
                region = "statement"
            kind = "section"
        elif region == "control":
            kind = "control"
        elif region == "memo":
            kind = "memo"
        elif trimmed.lower().startswith("of which"):
            kind = "of_which"
        else:
            kind = "leaf"

        formula = next((row.cells[c].formula for c in sorted(data_cols) if row.cells[c].formula), None)
        local_refs: list[int] = []
        external: list[dict] = []
        if formula:
            body = unwrap_tbd_guard(formula)
            local_refs, external = formula_refs(body)

        while stack and stack[-1].depth >= row.depth:
            stack.pop()
        parent = stack[-1].id if stack else None

        prefix = STATEMENT_PREFIX[sheet.kind]
        region_seg = {"memo": "memo", "control": "control"}.get(region)
        chain = [ln.label for ln in stack] + [trimmed]
        parts = [prefix] + ([region_seg] if region_seg else []) + [slug(x) for x in chain]
        base = ".".join(parts)
        ident = base
        if base in used:
            used[base] += 1
            ident = f"{base}_{used[base]}"
            duplicates.append(ident)
        else:
            used[base] = 1

        line = Line(
            id=ident,
            label=row.label,
            row_index=row.index,
            depth=row.depth,
            kind=kind,
            parent=parent,
            region=region,
            external_refs=external,
            notes=_row_notes(row),
            formula=formula,
        )
        lines.append(line)
        stack.append(line)
        if formula and kind not in ("section", "control"):
            pending.append((line, local_refs, formula))

    # Primes rendering convention: section headers and top-level (depth-0)
    # rollup rows are never toggle groups — their would-be children render
    # parentless at their own depth, so sections show as banners, grand
    # totals as plain rows, and only detail subtotals group their leaves.
    # Memo and control regions keep their own layout.
    by_id = {ln.id: ln for ln in lines}
    for ln in lines:
        if ln.region != "statement" or ln.parent is None:
            continue
        p = by_id.get(ln.parent)
        if p is not None and (p.kind == "section" or p.depth == 0):
            ln.parent = None

    by_row = {ln.row_index: ln for ln in lines}
    for line, local_refs, _formula in pending:
        refs = [r for r in local_refs if r != line.row_index]
        components = [
            by_row[r].id
            for r in refs
            if r in by_row and by_row[r].region == "statement"
        ]
        if components and not line.external_refs:
            # A rollup sums rows of its own statement. A formula that also
            # reads another sheet (the cash flow's "Non-stable assets received
            # (spent)" = minus the balance sheet change, less rows 7 and 28)
            # is a derived leaf, not a subtotal of those rows.
            line.components = components
            if line.kind == "leaf":
                low = line.label.strip().lower()
                line.kind = "total" if low.startswith("total") or low in _TOTAL_LABELS else "subtotal"
        elif line.kind == "leaf":
            # No statement-region components: the row sources its value
            # elsewhere (memo row, other sheet, or plain typed input).
            pass
    return Taxonomy(kind=sheet.kind, lines=lines, by_row=by_row, duplicate_ids=duplicates)


def _data_cells(row: Row) -> list:
    return [c for col, c in row.cells.items() if col >= 3]


def _has_figures(row: Row) -> bool:
    """A number or a formula in some month column."""
    return any(
        c.formula is not None or (c.value is not None and not isinstance(c.value, str))
        for c in _data_cells(row)
    )


def _is_text_only(row: Row) -> bool:
    """Words in the month columns and nothing else (a text table, not a line)."""
    return not _has_figures(row) and any(isinstance(c.value, str) for c in _data_cells(row))


def _row_notes(row: Row) -> list[str]:
    seen: list[str] = []
    for c in sorted(row.cells):
        note = row.cells[c].note
        if note and note not in seen:
            seen.append(note)
    return seen
