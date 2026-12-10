"""Top-level settlement writer + default output-path resolver.

Emits three artifacts per monthly run:
  - ``provenance.json``                                 (machine-readable,
                                                         large, regenerable,
                                                         **gitignored**)
  - ``summary.md``                                      (text-only, small,
                                                         deterministic —
                                                         the **PR-review
                                                         surface**, tracked
                                                         in git)
  - ``{prime}_settlement_{month_name}_{year}.xlsx``     (canonical
                                                         human-readable
                                                         multi-tab Excel,
                                                         tracked in git)

The xlsx is rendered by ``scripts.build_settlement_xlsx`` (subprocess —
reads only ``provenance.json``). The summary is rendered in-process by
``settle.load.summary.write_summary``. The Grove-shaped per-venue
re-attribution used by the xlsx is computed in-process by
``settle.load.cof_attribution.compute_sheet_rows``.

Historical artifacts (``pnl.md`` / ``pnl.csv`` / ``venues.csv`` /
``off_protocol.csv`` / ``grove_sheet.{md,csv,xlsx}``) have been retired.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from ..controls.assets import require_asset_controls
from ..domain.monthly_pnl import MonthlyPnL
from .dr_rewards import enrich_with_dr, load_dr
from .provenance import write_provenance
from .capital_exceptions import apply_capital_exceptions
from .settlement_adjustments import apply_settlement_adjustments
from .summary import write_summary

# settlement-cycle/src/settle/load/writer.py → parents[3] = settlement-cycle/
_REPO_ROOT = Path(__file__).resolve().parents[3]

_WRITE_LOCK = ".settlement-write.lock"


def _writer_lock_error(path: Path) -> FileExistsError:
    return FileExistsError(
        f"Settlement writer lock already exists: {path}. Another writer may be active. "
        "If a previous process was interrupted, verify it has stopped before removing the lock."
    )


@contextmanager
def _settlement_write_lock(output_dir: Path) -> Iterator[None]:
    """Reserve one destination across processes, including explicit overwrites."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / _WRITE_LOCK
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise _writer_lock_error(path) from exc
    try:
        os.write(fd, f"pid={os.getpid()}\n".encode())
        yield
    finally:
        os.close(fd)
        path.unlink()


def default_output_dir(prime_id: str, month: str) -> Path:
    """Resolve ``<repo>/settlements/<prime_id>/<month>/``.

    Settlement artifacts land inside this repo so the implementation is
    self-contained — no dependency on a sibling clone.

    Resolution order:
    1. ``SETTLE_OUTPUT_DIR`` env var (treated as the *root*; ``/<prime>/<month>/``
       is appended automatically).
    2. ``<repo>/settlements/`` (default).
    """
    base = Path(os.environ["SETTLE_OUTPUT_DIR"]).expanduser() if "SETTLE_OUTPUT_DIR" in os.environ \
        else _REPO_ROOT / "settlements"
    return base / prime_id / month


def check_settlement_destination(output_dir: Path, *, allow_overwrite: bool = False) -> None:
    """Prevent an unrelated rerun from replacing an existing settlement.

    An existing artifact is protected whether or not publication status is
    known. Reconciliation calculations should use a separate output directory.
    """
    lock = output_dir / _WRITE_LOCK
    if lock.exists() or lock.is_symlink():
        raise _writer_lock_error(lock)
    _check_existing_artifacts(output_dir, allow_overwrite=allow_overwrite)


def _check_existing_artifacts(output_dir: Path, *, allow_overwrite: bool) -> None:
    if allow_overwrite:
        return
    artifacts = [output_dir / name for name in ("summary.md", "provenance.json")]
    artifacts.extend(output_dir.glob("*_settlement_*.xlsx"))
    existing = sorted(p.name for p in artifacts if p.exists() or p.is_symlink())
    if existing:
        raise FileExistsError(
            f"Settlement artifacts already exist in {output_dir}: {', '.join(existing)}. "
            "Use a separate output directory for reconciliation; explicitly set "
            "allow_overwrite=True (CLI: --allow-overwrite) only for an intentional replacement."
        )


def write_settlement(
    pnl: MonthlyPnL,
    output_dir: Path,
    *,
    sources: dict[str, str] | None = None,
    reference_rates: dict | None = None,
    allow_overwrite: bool = False,
    dr_pending: bool = False,
) -> dict[str, Path]:
    """Write provenance.json + the canonical settlement xlsx.

    Existing artifacts are protected by default. ``allow_overwrite=True`` is
    an explicit replacement, not a claim that historical calculations match
    the rate or source methodology of the saved report.

    Returns ``{"provenance": Path, "xlsx": Path}``.

    ``dr_pending=True`` marks a report written before the month's finalized
    DR exists: provenance carries ``distribution_rewards_status: pending``
    and DR plus the totals that include it render as TBD until
    ``refresh_dr_only`` patches the real value in.

    The xlsx is built by invoking ``scripts/build_settlement_xlsx.py``
    as a subprocess — keeps the script's CLI-callable shape stable AND
    avoids pulling the openpyxl render path into the compute layer's
    import graph. Falls back to a direct call when the script isn't
    importable (e.g., reduced-distribution installs).
    """
    if pnl.is_provisional:
        raise ValueError("Partial-month results must use write_revenue_preview, not canonical settlements")
    check_settlement_destination(output_dir, allow_overwrite=allow_overwrite)
    asset_controls = require_asset_controls(pnl, repo_root=_REPO_ROOT)
    with _settlement_write_lock(output_dir):
        # Another run may have finished since the preflight. Recheck while
        # holding the exclusive lock before touching any saved artifacts.
        _check_existing_artifacts(output_dir, allow_overwrite=allow_overwrite)
        return _write_settlement_artifacts(
            pnl, output_dir, sources=sources, reference_rates=reference_rates,
            asset_controls=asset_controls, dr_pending=dr_pending,
        )


def _write_settlement_artifacts(
    pnl: MonthlyPnL, output_dir: Path, *,
    sources: dict[str, str] | None,
    reference_rates: dict | None,
    asset_controls: dict,
    dr_pending: bool = False,
) -> dict[str, Path]:
    """Render artifacts while the caller holds the destination's writer lock."""

    # Populate distribution rewards (+ per-ref-code breakdown) from the
    # settle-dr-dune reconciliation workbook. No-op when the submodule is
    # absent or the prime has no tagged DR — see ``dr_rewards.enrich_with_dr``.
    pnl = enrich_with_dr(pnl)

    prov_path = write_provenance(
        pnl, output_dir / "provenance.json", sources=sources,
    )
    payload = json.loads(prov_path.read_text())
    payload["asset_controls"] = asset_controls
    if dr_pending:
        if pnl.distribution_rewards != 0 or pnl.dr_breakdown:
            raise ValueError("A pending-DR report cannot already carry distribution rewards")
        payload["distribution_rewards_status"] = "pending"
    if reference_rates is not None:
        payload["close_reference_rate_provenance"] = reference_rates
    apply_settlement_adjustments(payload)
    apply_capital_exceptions(payload)
    prov_path.write_text(json.dumps(payload, indent=2))
    written: dict[str, Path] = {
        "provenance": prov_path,
        "summary":    write_summary(prov_path, output_dir / "summary.md"),
    }

    # Build the canonical xlsx (subprocess — keeps the CLI shape, avoids
    # importing openpyxl at compute time).
    month_str = f"{pnl.month.year}-{pnl.month.month:02d}"
    xlsx_path = _build_canonical_xlsx(pnl.prime_id, month_str, output_dir)
    if xlsx_path is not None:
        written["xlsx"] = xlsx_path

    return written


def write_revenue_preview(
    pnl: MonthlyPnL, output_dir: Path, *, sources: dict[str, str] | None = None,
) -> dict[str, Path]:
    """Write an isolated provisional report, without monthly DR or XLSX."""
    if not pnl.is_provisional:
        raise ValueError("Completed-month results must use write_settlement")
    preview_dir = output_dir / "as-of" / pnl.as_of.isoformat()
    preview_dir.mkdir(parents=True, exist_ok=True)
    provenance = write_provenance(pnl, preview_dir / "provenance.json", sources=sources)
    return {"provenance": provenance,
            "summary": write_summary(provenance, preview_dir / "summary.md")}


def _build_canonical_xlsx(prime_id: str, month_str: str, output_dir: Path) -> Path | None:
    """Render the canonical xlsx from ``output_dir/provenance.json`` via the
    ``build_settlement_xlsx`` script. Returns the path, or ``None`` on a
    render failure / missing script (never raises — the provenance.json is
    already the canonical record)."""
    script = _REPO_ROOT / "scripts" / "build_settlement_xlsx.py"
    if not script.exists():
        return None
    try:
        subprocess.run(
            [sys.executable, str(script), "--prime", prime_id, "--month", month_str,
             "--output-dir", str(output_dir.resolve())],
            check=True, capture_output=True, text=True, timeout=60,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    xlsx_path = output_dir / _output_filename(prime_id, month_str)
    return xlsx_path if xlsx_path.exists() else None


# Demand-side components that the summary renderer emits and that
# ``write_provenance`` writes unconditionally. A provenance file MISSING one of
# these predates that primitive, so re-rendering it would silently drop the
# line from an already-published report — skybase 2026-01…06 lost
# ``governance accessibility rewards`` (January demand-side 314,251.68 →
# 222,064.54) exactly this way. Absent is not the same as zero, and only the
# absent case is unsafe.
_DEMAND_SIDE_FIELDS = ("gar", "chronicle_points")


def refresh_dr_only(
    prime_id: str,
    months: set[str] | None = None,
) -> list[Path]:
    """Refresh ONLY Distribution Rewards in already-written settlements.

    For each existing ``settlements/<prime_id>/<month>/provenance.json``, patch
    the DR fields from the settle-dr-dune workbook and re-render summary.md +
    xlsx. **No recompute** — no RPC / Dune calls. Requires a prior full run
    (the provenance.json must exist). The patch is idempotent: it applies the
    delta vs the current ``distribution_rewards`` so re-running is safe and
    submodule updates flow through.

    ``months`` restricts the refresh to a set of ``YYYY-MM`` labels; the
    default touches every month that has a provenance file. Without it a
    single-month DR bump re-renders the whole history, which is how the
    schema-drift regression above reached six published skybase reports.

    Months whose provenance predates a demand-side primitive are SKIPPED with
    a loud message rather than re-rendered — see ``_DEMAND_SIDE_FIELDS``.
    """
    base = _REPO_ROOT / "settlements" / prime_id
    if not base.exists():
        print(f"no settlements/{prime_id}/ — run a full settlement first")
        return []
    updated: list[Path] = []
    matched = 0        # months the --months filter actually selected
    for prov_path in sorted(base.glob("*/provenance.json")):
        with prov_path.open() as f:
            prov = json.load(f)
        month = prov.get("month") or f"{prov['period']['start'][:7]}"
        if months is not None and month not in months:
            continue
        matched += 1
        stale_fields = [
            f for f in _DEMAND_SIDE_FIELDS if f not in (prov.get("results") or {})
        ]
        if stale_fields:
            print(
                f"  {month}: SKIPPED — provenance predates "
                f"{', '.join(stale_fields)} and re-rendering would drop "
                f"{'that line' if len(stale_fields) == 1 else 'those lines'} "
                f"from the published report. Re-run a full settlement for "
                f"this month first."
            )
            continue
        dr = load_dr(prime_id, month)
        if dr is None:
            # No DR source for this prime/month (unmapped prime, missing
            # submodule, or out-of-range month) — leave the report untouched
            # rather than destructively zeroing a previously-published value.
            print(f"  {month}: no DR data — left unchanged")
            continue
        results = prov["results"]
        new = dr["total"]
        par = Decimal(str(results.get("prime_agent_revenue", "0")))
        ar = Decimal(str(results.get("agent_rate", "0")))
        sky = Decimal(str(results.get("sky_revenue", "0")))
        # Demand-side components that live alongside DR in the totals —
        # dropping them here silently strips them from a previously
        # published provenance (Grove: chronicle_points; Skybase: gar).
        cp = Decimal(str(results.get("chronicle_points", "0")))
        gar = Decimal(str(results.get("gar", "0")))
        # Recompute the dependent totals from components (not a delta patch),
        # so an already-stale provenance is corrected and the result is
        # idempotent. Mirrors MonthlyPnL.prime_agent_total_revenue and the
        # __post_init__ monthly_pnl invariant.
        results["distribution_rewards"] = str(new)
        results["prime_agent_total_revenue"] = str(par + ar + new + cp + gar)
        results["monthly_pnl"] = str(par + ar + new + cp + gar - sky)
        prov["dr_breakdown"] = [
            {"ref_code": r["ref_code"], "amount": str(r["amount"]), "notes": r["notes"]}
            for r in dr["rows"]
        ]
        prov.pop("distribution_rewards_status", None)
        apply_settlement_adjustments(prov)
        apply_capital_exceptions(prov)
        with prov_path.open("w") as f:
            json.dump(prov, f, indent=2)
        out_dir = prov_path.parent
        write_summary(prov_path, out_dir / "summary.md")
        _build_canonical_xlsx(prime_id, month, out_dir)
        print(f"  {month}: distribution_rewards={float(new):,.2f} ({len(dr['rows'])} ref codes)")
        updated.append(out_dir)
    if months is not None and matched == 0:
        # An explicit --months that selected NO month must not read as
        # success: the plan-based runners fail loud on a zero-match filter and
        # this path should behave the same way. Only reported when the filter
        # itself matched nothing — a month that matched but carried no DR (a
        # prime with no DR group, e.g. obex) already says so on its own line.
        on_disk = sorted(d.parent.name for d in base.glob("*/provenance.json"))
        print(
            f"  --months {','.join(sorted(months))}: no such month on disk. "
            f"Months with a provenance.json under settlements/{prime_id}/: "
            f"{', '.join(on_disk) if on_disk else '(none)'}"
        )
    return updated


_MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)


def _output_filename(prime_id: str, month: str) -> str:
    """Return ``{prime}_settlement_{month_name}_{year}.xlsx``.

    Mirrors ``scripts.build_settlement_xlsx._output_filename`` so the
    writer can predict the xlsx path without re-importing the script.
    """
    year, m = month.split("-")
    return f"{prime_id}_settlement_{_MONTH_NAMES[int(m) - 1]}_{year}.xlsx"
