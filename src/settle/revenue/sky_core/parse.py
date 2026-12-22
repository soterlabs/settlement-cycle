"""Load the Sky Core workbook snapshots: validate, type, and index the grid.

The snapshots are produced by ``scripts/extract_sky_core_workbook.py`` from
the operator's committed workbook (see the PRD,
docs/reporting/PRD_sky_core_statements.md). This module loads them via
``importlib.resources`` (the entity-input pattern) and validates on load the
way ``monthly_reports`` validates its bundled snapshots: schema tag, workbook
SHA-256 against the file sitting next to the snapshots, and the extraction
census against the sidecar.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from importlib.resources import files
from typing import Any

SNAPSHOT_SCHEMA = "sky-core-workbook-snapshot.v1"
ESTIMATE_FILL = "FFF4CCCC"
ESTIMATE_FONT = "FFCC0000"

# Statement kind → snapshot file (statement kinds only; the cluster snapshot
# is reference data).
SNAPSHOTS = {
    "income": "sky-core-income-statement.v1.json",
    "balance": "sky-core-balance-sheet.v1.json",
    "cash_flow": "sky-core-cash-flow.v1.json",
}
STATEMENT_SHEETS = {
    "income": "Income Statement - Sky Core",
    "balance": "Balance Sheet - Sky Core",
    "cash_flow": "Cash Flow Statement - Sky Core",
}

_HEADER_ROW = 2
_LABEL_COL = 2
_FIRST_DATA_COL = 3
_COORD_RE = re.compile(r"([A-Z]+)(\d+)")


@dataclass(frozen=True)
class Cell:
    row: int
    col: int
    coord: str
    value: Any = None
    formula: str | None = None
    note: str | None = None
    font_color: str | None = None
    fill_color: str | None = None
    fmt: str | None = None

    @property
    def is_estimate(self) -> bool:
        # The tab's legend (row 1, "Red cells = estimates") carries the
        # marking: a light-red fill since the 22 Dec 2026 workbook. Red font
        # is the earlier marking, still on the SPK/GROVE "at that price" memo
        # rows (notes: "Estimate: units x price").
        return self.fill_color == ESTIMATE_FILL or self.font_color == ESTIMATE_FONT


@dataclass
class Row:
    index: int
    label: str
    depth: int
    cells: dict[int, Cell] = field(default_factory=dict)

    @property
    def has_data(self) -> bool:
        return any(c.col >= _FIRST_DATA_COL and c.value is not None for c in self.cells.values())


@dataclass
class Sheet:
    kind: str
    name: str
    months: list[tuple[int, str]]  # (column, "YYYY-MM") in workbook order
    rows: list[Row]
    source: dict

    def cell(self, row: int, col: int) -> Cell | None:
        for r in self.rows:
            if r.index == row:
                return r.cells.get(col)
        return None


def _load_json(name: str) -> dict:
    return json.loads(files(__package__).joinpath("inputs", name).read_text(encoding="utf-8"))


def _sidecar() -> dict:
    return _load_json("sky-core-workbook.v1.source.json")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def load_sheet(kind: str) -> Sheet:
    """One statement sheet, validated. Raises ValueError on any mismatch."""
    if kind not in SNAPSHOTS:
        raise ValueError(f"Unknown Sky Core statement kind {kind!r}")
    doc = _load_json(SNAPSHOTS[kind])
    if doc.get("schema_version") != SNAPSHOT_SCHEMA:
        raise ValueError(f"{SNAPSHOTS[kind]}: unexpected schema_version")
    if doc["sheet"]["name"] != STATEMENT_SHEETS[kind]:
        raise ValueError(
            f"{SNAPSHOTS[kind]}: sheet is {doc['sheet']['name']!r}, expected {STATEMENT_SHEETS[kind]!r}"
        )

    src = doc["source"]
    raw = files(__package__).joinpath("inputs", src["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != src["sha256"]:
        raise ValueError(f"{SNAPSHOTS[kind]}: workbook {src['file']} no longer matches its pinned SHA-256")

    # Census is counted exactly as scripts/extract_sky_core_workbook.py does:
    # over every recorded cell of every row (labels included).
    months: list[tuple[int, str]] = []
    rows: list[Row] = []
    census = {"cells": 0, "values": 0, "formulas": 0, "notes": 0}
    for line in doc["rows"]:
        cells: dict[int, Cell] = {}
        label = ""
        for coord, c in line["cells"].items():
            m = _COORD_RE.fullmatch(coord)
            if not m:
                raise ValueError(f"{SNAPSHOTS[kind]}: bad coordinate {coord!r}")
            col, row = _col_index(m.group(1)), int(m.group(2))
            cell = Cell(
                row=row,
                col=col,
                coord=coord,
                value=c.get("v"),
                formula=c.get("f"),
                note=c.get("note"),
                font_color=c.get("font_color"),
                fill_color=c.get("fill_color"),
                fmt=c.get("fmt"),
            )
            if col == _LABEL_COL and isinstance(cell.value, str):
                label = cell.value
            census["cells"] += 1
            if cell.value is not None:
                census["values"] += 1
            if cell.formula is not None:
                census["formulas"] += 1
            if cell.note is not None:
                census["notes"] += 1
            if line["row"] == _HEADER_ROW and isinstance(cell.value, str) and "T" in cell.value:
                d = datetime.fromisoformat(cell.value)
                if col >= _FIRST_DATA_COL:
                    months.append((col, f"{d.year:04d}-{d.month:02d}"))
            cells[col] = cell
        rows.append(
            Row(index=line["row"], label=label, depth=(len(label) - len(label.lstrip())) // 4, cells=cells)
        )
    if not months and any(r.has_data for r in rows):
        raise ValueError(f"{SNAPSHOTS[kind]}: data rows but no month columns found")
    if len({m for _, m in months}) != len(months):
        raise ValueError(f"{SNAPSHOTS[kind]}: duplicate month columns")

    recorded = next((s for s in _sidecar()["snapshots"] if s["file"] == SNAPSHOTS[kind]), None)
    if recorded is None:
        raise ValueError(f"sidecar has no census entry for {SNAPSHOTS[kind]}")
    for key in census:
        if census[key] != recorded[key]:
            raise ValueError(
                f"{SNAPSHOTS[kind]}: census mismatch on {key}: snapshot has {census[key]}, "
                f"sidecar recorded {recorded[key]}"
            )

    return Sheet(kind=kind, name=doc["sheet"]["name"], months=months, rows=rows, source=src)


def inception() -> str:
    """First month the workbook reports (Nov 2019)."""
    return "2019-11"


def month_end(month: str) -> date:
    y, m = int(month[:4]), int(month[5:7])
    return date(y, m, calendar.monthrange(y, m)[1])
