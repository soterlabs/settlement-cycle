#!/usr/bin/env python
"""Extract the Sky Core financial reporting workbook into versioned JSON snapshots.

Source of truth: ``src/settle/revenue/sky_core/inputs/sky-core-financial-reporting.v1.xlsx``
(the operator's Google Sheets export). The workbook is itself machine-generated
(its notes reference the operator's ``Build/scripts/skycore_*.py`` and
``Build/raw/skycore/*.json`` inputs), so the bytes in the file are the reviewed
artifacts we consume.

Per sheet this writes a snapshot JSON next to the workbook:

    sky-core-<statement>.v1.json

Each snapshot is self-describing (``schema_version`` + source file + SHA-256,
the same header style as the entity inputs' ``official-settlement-post.v1``
and expenses snapshots) and carries, per cell, everything potentially
useful — not just the values:

    v            cached value (exact; datetimes as ISO strings)
    f            formula, when the cell is computed
    note         cell note text, verbatim (methodology, SC-decision references)
    note_author  note author, when recorded
    font_color   non-default font colour (red = estimate; grey shades = row roles)
    fill_color   non-default solid fill colour
    fmt          number format, when not General
    link         hyperlink target, when present

Default (black) font colours, empty cells and General formats are omitted.
Rows are emitted one JSON object per line, so a snapshot diff is reviewable.
Re-running on an unchanged workbook reproduces byte-identical snapshots; the
extraction timestamp lives only in the sidecar
(``sky-core-workbook.v1.source.json``), which also carries the workbook
provenance and per-snapshot checksums.

The cluster sheet is extracted too — it is reference data (the reporting
perimeter), not an API surface. The cash-flow sheet is a placeholder today;
its snapshot records exactly that.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import openpyxl

_REPO = Path(__file__).resolve().parents[1]
_DEFAULT_INPUTS = _REPO / "src" / "settle" / "revenue" / "sky_core" / "inputs"

SNAPSHOT_SCHEMA = "sky-core-workbook-snapshot.v1"
SIDECAR_SCHEMA = "sky-core-workbook-source.v1"


# Sheet name → snapshot file stem. Unknown future sheets fall back to a slug,
# so a new statement tab can never be silently dropped.
_SHEET_STEMS = {
    "Cluster": "sky-core-cluster",
    "Balance Sheet - Sky Core": "sky-core-balance-sheet",
    "Income Statement - Sky Core": "sky-core-income-statement",
    "Cash Flow Statement - Sky Core": "sky-core-cash-flow",
}

# Font colours that mean "default black" in this export; anything else is
# information (red = estimate, grey shades = row roles) and is recorded.
_DEFAULT_FONT_RGB = {"FF000000", None}
_DEFAULT_FONT_INDEXED = {64}


def _slug(name: str) -> str:
    return name.strip().lower().replace(" - ", "-").replace(" ", "-").replace("/", "-")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _color_str(color) -> str | None:
    """Encode a non-default font/fill colour as a compact string, else None."""
    if color is None:
        return None
    t = color.type
    if t == "rgb":
        rgb = color.rgb
        if rgb in _DEFAULT_FONT_RGB:
            return None
        return str(rgb)
    if t == "theme":
        tint = getattr(color, "tint", 0.0) or 0.0
        if not tint:
            return None  # theme black, the workbook's default text colour
        return f"theme{color.theme}+tint{tint:g}"
    if t == "indexed":
        if color.indexed in _DEFAULT_FONT_INDEXED:
            return None
        return f"indexed{color.indexed}"
    return None


def _fill_str(cell) -> str | None:
    fill = cell.fill
    if fill is None or fill.fill_type in (None, "none"):
        return None
    s = _color_str(fill.start_color)
    return s if s else (f"pattern:{fill.fill_type}" if fill.fill_type != "solid" else None)


def _value(v):
    if isinstance(v, datetime):
        return v.isoformat()
    return v


def _cell_record(vcell, fcell) -> dict | None:
    """One cell → the dict of everything it carries; None when fully default."""
    rec: dict = {}
    v = _value(vcell.value)
    if v is not None:
        rec["v"] = v
    if isinstance(fcell.value, str) and fcell.value.startswith("="):
        rec["f"] = fcell.value
    if vcell.comment is not None and vcell.comment.text:
        rec["note"] = vcell.comment.text
        if vcell.comment.author:
            rec["note_author"] = vcell.comment.author
    fc = _color_str(vcell.font.color)
    if fc:
        rec["font_color"] = fc
    fl = _fill_str(vcell)
    if fl:
        rec["fill_color"] = fl
    if vcell.number_format and vcell.number_format != "General":
        rec["fmt"] = vcell.number_format
    if vcell.hyperlink is not None:
        rec["link"] = vcell.hyperlink.target
    return rec or None


def _hidden_dims(dims) -> list:
    return sorted(k for k, d in dims.items() if d.hidden)


def extract_sheet(wv_sheet, wf_sheet) -> tuple[dict, list[dict]]:
    """``(sheet header, row records)`` — rows only where at least one cell records."""
    header = {
        "name": wv_sheet.title,
        "state": wv_sheet.sheet_state,
        "dimensions": wv_sheet.dimensions,
        "max_row": wv_sheet.max_row,
        "max_column": wv_sheet.max_column,
        "merged_ranges": sorted(str(r) for r in wv_sheet.merged_cells.ranges),
        "hidden_rows": _hidden_dims(wv_sheet.row_dimensions),
        "hidden_columns": _hidden_dims(wv_sheet.column_dimensions),
        "conditional_formatting": [
            f"{rng.sqref}:{rule.type}" for rng in wv_sheet.conditional_formatting
            for rule in rng.rules
        ],
    }
    rows: list[dict] = []
    for vrow in wv_sheet.iter_rows():
        cells = {}
        for vcell in vrow:
            fcell = wf_sheet.cell(row=vcell.row, column=vcell.column)
            rec = _cell_record(vcell, fcell)
            if rec is not None:
                cells[vcell.coordinate] = rec
        if cells:
            rows.append({"row": vrow[0].row if vrow else vcell.row, "cells": cells})
    return header, rows


def write_snapshot(path: Path, source: dict, sheet_header: dict, rows: list[dict]) -> dict:
    """Emit one JSON object per row inside a hand-assembled valid JSON document.

    Kept deterministic: no timestamps, stable iteration order, compact row lines.
    """
    doc_head = {
        "schema_version": SNAPSHOT_SCHEMA,
        "source": source,
        "sheet": sheet_header,
        "rows": None,  # replaced by the emitted lines below
    }
    row_lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows]
    prefix = json.dumps(doc_head, ensure_ascii=False, indent=1)
    prefix = prefix[: prefix.rindex('"rows"')] + '"rows": [\n' + ",\n".join(row_lines) + "\n ]\n}"
    path.write_text(prefix, encoding="utf-8", newline="\n")
    # Self-check: the hand-assembled document must parse and round-trip.
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert len(loaded["rows"]) == len(rows), f"{path.name}: row count mismatch"
    assert loaded["rows"] == rows, f"{path.name}: row content mismatch"
    census = {
        "rows": len(rows),
        "cells": sum(len(r["cells"]) for r in rows),
        "values": sum(1 for r in rows for c in r["cells"].values() if "v" in c),
        "formulas": sum(1 for r in rows for c in r["cells"].values() if "f" in c),
        "notes": sum(1 for r in rows for c in r["cells"].values() if "note" in c),
        "font_colored": sum(1 for r in rows for c in r["cells"].values() if "font_color" in c),
        "fills": sum(1 for r in rows for c in r["cells"].values() if "fill_color" in c),
    }
    return census


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workbook", type=Path,
                    default=_DEFAULT_INPUTS / "sky-core-financial-reporting.v1.xlsx")
    ap.add_argument("--out-dir", type=Path, default=_DEFAULT_INPUTS)
    ap.add_argument("--label", default="v1", help="version label used in file names")
    args = ap.parse_args()

    wb_path: Path = args.workbook
    if not wb_path.exists():
        print(f"error: workbook not found: {wb_path}", file=sys.stderr)
        return 2

    source = {
        "file": wb_path.name,
        "sha256": _sha256(wb_path),
        "size": wb_path.stat().st_size,
    }
    wv = openpyxl.load_workbook(wb_path, data_only=True)
    wf = openpyxl.load_workbook(wb_path, data_only=False)
    props = wv.properties
    workbook_properties = {
        k: _value(getattr(props, k, None))
        for k in ("creator", "lastModifiedBy", "created", "modified", "title", "description")
        if getattr(props, k, None) is not None
    }

    print(f"workbook: {wb_path.name} sha256={source['sha256'][:16]}… size={source['size']:,} B")
    print(f"{'sheet':34} {'snapshot file':38} {'rows':>5} {'cells':>6} {'values':>7} {'formulas':>8} {'notes':>6} {'colored':>8}")
    snapshots = []
    for name in wv.sheetnames:
        stem = _SHEET_STEMS.get(name, _slug(name))
        out_path = args.out_dir / f"{stem}.{args.label}.json"
        sheet_header, rows = extract_sheet(wv[name], wf[name])
        census = write_snapshot(out_path, source, sheet_header, rows)
        snapshots.append({"file": out_path.name, "sheet": name, **census,
                          "sha256": _sha256(out_path)})
        print(f"{name:34} {out_path.name:38} {census['rows']:>5} {census['cells']:>6} "
              f"{census['values']:>7} {census['formulas']:>8} {census['notes']:>6} "
              f"{census['font_colored']:>8}")

    sidecar = {
        "schema_version": SIDECAR_SCHEMA,
        "source": {
            **source,
            # Operator provenance, completed at commit time.
            "source_workbook_url": None,
            "exported_by": None,
        },
        "workbook_properties": workbook_properties,
        "extracted_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "extractor": {
            "script": "scripts/extract_sky_core_workbook.py",
            "openpyxl": openpyxl.__version__,
        },
        "snapshots": snapshots,
    }
    sidecar_path = args.out_dir / f"sky-core-workbook.{args.label}.source.json"
    sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8", newline="\n")
    print(f"sidecar: {sidecar_path.name} ({len(snapshots)} snapshots)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
