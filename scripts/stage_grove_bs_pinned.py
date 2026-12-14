#!/usr/bin/env python3
"""Re-project the Grove balance-sheet dashboard view with history pinned.

The approved release renders January-September from accounting-reference
entity publications. Native months published later supersede them by
publication order, so an unpinned candidate would regress those months to
unavailable rows (receivables, payables, wallet breakdowns, equity). This
command pins January-September to the revisions recorded in the current
approved release's Grove balance-sheet selection, advances October-December
to the latest eligible publications produced by code merged into this branch,
and publishes one append-only compact dashboard publication.

Checks, always run: every pinned month resolves to its recorded revision, the
pinned documents are accounting-reference publications, January-September
value cells are identical to the approved release, and dropped layout rows
carry no displayed history. ``--publish`` writes the publication; release
staging stays with ``scripts/approved_dashboard_release.py`` (retain every
scope except ``grove:balance-sheet``).
"""
from __future__ import annotations

import argparse
import calendar
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import settle  # noqa: E402,F401  # loads .env
from settle.revenue import dashboard_publications as candidates  # noqa: E402
from settle.revenue.approved_dashboard import release_manifest, release_pointer  # noqa: E402
from settle.revenue.entity import store as entity_store  # noqa: E402
from settle.revenue.entity.project import annual, decode  # noqa: E402
from settle.store.db import connect  # noqa: E402


PRIME, YEAR, VIEW, KIND = "grove", 2026, "balance-sheet", "balance"
POLICY = PRIME + "-entity.events.v1"
PUBLICATIONS = ROOT / "reporting-publications"
PINNED_MONTHS = [f"2026-{m:02d}" for m in range(1, 10)]
ADVANCED_MONTHS = ("2026-10", "2026-11", "2026-12")


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args]).decode().strip()


def merged_into_head(code: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", code, "HEAD"],
        capture_output=True,
    ).returncode == 0


def approved_statement():
    pointer, _ = release_pointer(PUBLICATIONS)
    manifest = release_manifest(PUBLICATIONS, pointer["release"])
    row = next(r for r in manifest["statements"] if (r["prime"], r["view"]) == (PRIME, VIEW))
    body = json.loads((PUBLICATIONS / "statements" / f"{row['revision']}.json").read_bytes())
    return pointer["release"], row, body["report"]


def advanced_revisions(conn, as_of, allow_unmerged):
    """Latest eligible merged-code publication for each advanced month."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT cutoff, revision_id, code_version FROM reporting_entity_months
               WHERE prime=%s AND policy_version=%s
                 AND cutoff BETWEEN %s AND %s
               ORDER BY cutoff DESC, publication_order DESC""",
            (PRIME, POLICY, date(YEAR, 10, 1), as_of),
        )
        rows = cur.fetchall()
    chosen = {}
    for cutoff, revision, code in rows:
        month = str(cutoff)[:7]
        if month not in ADVANCED_MONTHS or month in chosen:
            continue
        number = int(month[5:])
        last = date(YEAR, number, calendar.monthrange(YEAR, number)[1])
        if last <= as_of and str(cutoff) != str(last):
            continue  # complete months must resolve at their month end
        if not merged_into_head(code) and not allow_unmerged:
            continue
        chosen[month] = (revision, code)
    missing = [m for m in ADVANCED_MONTHS if m not in chosen]
    if missing:
        raise SystemExit(f"No merged-code publication for: {', '.join(missing)}")
    return chosen


def cells(lines, months):
    result = {}
    for line in lines:
        for month, cell in (line.get("values") or {}).items():
            if month in months:
                result[(line["id"], month)] = (
                    cell.get("status"),
                    cell.get("value"),
                    cell.get("known_value"),
                )
    return result


def check_history(previous, report):
    old = cells(previous["lines"], PINNED_MONTHS)
    new = cells(report["lines"], PINNED_MONTHS)
    changed = {k for k in old.keys() & new.keys() if old[k] != new[k]}
    if changed:
        sample = ", ".join(f"{k[0]}@{k[1]}" for k in sorted(changed)[:5])
        raise SystemExit(f"{len(changed)} January-September cells changed: {sample}")
    removed = {k: v for k, v in old.items() if k not in new}
    offenders = {k: v for k, v in removed.items() if v[0] not in ("unavailable", "future")}
    if offenders:
        sample = ", ".join(f"{k[0]}@{k[1]}={v[0]}" for k, v in sorted(offenders.items())[:5])
        raise SystemExit(f"Dropped layout rows carried displayed history: {sample}")
    return dict(
        removed_rows=sorted({k[0] for k in removed}),
        added_rows=sorted({k[0] for k in new.keys() - old.keys()}),
    )


def check_pinned_reference(report, pins):
    for month, revision in pins.items():
        entry = report["source_manifest"].get(revision)
        if not entry:
            raise SystemExit(f"{month}: pinned revision {revision[:10]} missing from the manifest")
        if not entry.get("accounting_reference"):
            raise SystemExit(f"{month}: pinned revision {revision[:10]} is not a reference publication")


def check_periods(report, pins, advanced):
    for period in report["periods"]:
        month = period["key"]
        expected = pins[month] if month in pins else advanced[month][0]
        if period["revision"] != expected:
            raise SystemExit(
                f"{month} resolved to {period['revision'][:10]} instead of {expected[:10]}"
            )


def status_counts(lines):
    counts = {}
    for line in lines:
        for month, cell in (line.get("values") or {}).items():
            if month in ADVANCED_MONTHS:
                key = (month, cell.get("status"))
                counts[key] = counts.get(key, 0) + 1
    return {f"{month}:{status}": n for (month, status), n in sorted(counts.items())}


def pinned_months():
    """January-September revision pins recorded in the approved statement."""
    _, _, previous = approved_statement()
    selection = decode(previous["selection"], PRIME, YEAR, KIND)
    pins = {f"2026-{m:02d}": r for m, r in enumerate(selection["revisions"][:9], start=1)}
    if any(r is None for r in pins.values()):
        raise SystemExit("The approved release does not pin all January-September months")
    return pins


def pinned_report(conn, as_of, allow_unmerged, pins=None):
    """Annual Grove balance-sheet report with January-September pinned to the
    approved release's reference revisions and October-December advanced to the
    latest eligible merged-code publications."""
    pins = pins or pinned_months()
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        advanced = advanced_revisions(conn, as_of, allow_unmerged)
        revisions = [pins[m] for m in PINNED_MONTHS] + [
            advanced[m][0] for m in ADVANCED_MONTHS
        ]
        rows = entity_store.year_rows(conn, PRIME, YEAR, as_of, revisions, balance=True)
        try:
            report = annual(
                PRIME, YEAR, as_of, rows, KIND,
                dict(
                    prime=PRIME, year=YEAR, as_of=str(as_of),
                    policy_version=POLICY, kind=KIND, revisions=revisions,
                ),
            )
        except LookupError as exc:
            raise SystemExit(f"Pin resolution failed: {exc}") from None
    return report, advanced, pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=None)
    parser.add_argument("--publish", action="store_true", help="Write the dashboard publication")
    parser.add_argument(
        "--allow-unmerged",
        action="store_true",
        help="Advance October-December to candidate publications from unmerged code",
    )
    args = parser.parse_args()

    as_of = args.as_of or min(date.today() - timedelta(days=1), date(YEAR, 12, 31))
    if as_of >= date.today():
        raise SystemExit("as-of must be a completed UTC day")

    release_key, row, previous = approved_statement()
    pins = pinned_months()
    print(
        f"approved release {release_key[:12]}: grove balance-sheet {row['revision'][:12]} "
        f"as_of {row['as_of']}"
    )

    with connect(autocommit=True) as conn:
        report, advanced, pins = pinned_report(conn, as_of, args.allow_unmerged, pins)
        check_history(previous, report)
        check_pinned_reference(report, pins)
        check_periods(report, pins, advanced)
        revision, body = candidates.project(report, PRIME, YEAR, VIEW, as_of)
        published = None
        if args.publish:
            code = git("rev-parse", "HEAD")
            inputs = candidates.fingerprint(conn, PRIME, VIEW, as_of, code, None)
            candidates.publish(conn, PRIME, YEAR, VIEW, as_of, revision, body, inputs)
            published = revision

    print(
        json.dumps(
            dict(
                as_of=str(as_of),
                revision=revision,
                published=bool(published),
                advanced={m: [rev[:12], code[:12]] for m, (rev, code) in advanced.items()},
                layout=check_history(previous, report),
                advanced_month_status=dict(
                    before=status_counts(previous["lines"]),
                    after=status_counts(report["lines"]),
                ),
            ),
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
