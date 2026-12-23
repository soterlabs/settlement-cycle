"""Stage or verify exact, immutable dashboard payloads for a data pull request."""

import argparse
import gzip
import json
import subprocess
from datetime import date
from decimal import Decimal, localcontext
from itertools import chain
from pathlib import Path

from settle.revenue import approved_dashboard as approved
from settle.revenue import dashboard_publications as candidates
from settle.revenue import statement_layout
from settle.revenue.entity.project import amount, combine, grove_reward_layout, inactive, known
from settle.revenue.verification import digest

PREFIX = "reporting-publications"


def git(*args):
    return subprocess.check_output(["git", "-C", str(approved.ROOT.parent), *args])


def tracked(root, ref, path):
    return git("show", f"{ref}:{root.relative_to(approved.ROOT.parent)}/{path}")


def merged_ids(root, ref, keys):
    result = {}
    for key in keys:
        path = f"{root.relative_to(approved.ROOT.parent)}/releases/{key}.json"
        commit = git("log", "-1", "--first-parent", "--format=%H", ref, "--", path).decode().strip()
        if not approved.COMMIT.fullmatch(commit):
            raise ValueError(f"{key} is not in approved history at {ref}")
        result[key] = commit
    return result


def verify(root, base):
    pointer, unresolved = approved.release_pointer(root)
    if base:
        changes = (
            git("diff", "--name-status", "--no-renames", base, "--", PREFIX).decode().splitlines()
        )
        baseline_path = f"{PREFIX}/current.json"
        for change in changes:
            status, path = change.split("\t")
            if path == baseline_path:
                continue
            if status != "A":
                raise ValueError(f"Existing release files are immutable: {path}")
            if not path.startswith((f"{PREFIX}/releases/", f"{PREFIX}/statements/")):
                raise ValueError(f"Unexpected release file: {path}")
        if not git("ls-tree", base, "--", baseline_path):
            if pointer["baseline"] != pointer["release"] or pointer["commits"]:
                raise ValueError("First release must be the baseline with no prior Git revisions")
        else:
            previous = json.loads(tracked(root, base, "current.json"))
            if previous["baseline"] != pointer["baseline"]:
                raise ValueError("The baseline may only be set on the first release")
            if previous != pointer:
                paths = (
                    git("ls-tree", "-r", "--name-only", base, "--", f"{PREFIX}/releases")
                    .decode()
                    .splitlines()
                )
                existing = merged_ids(root, base, [Path(path).stem for path in paths])
                if pointer["commits"] != existing or unresolved & existing.keys():
                    raise ValueError("Release index must pin the commits already approved on main")
    # Use distinct dummy Git identifiers for files still being reviewed.
    ids = {key: key[:40] for key in pointer["commits"].keys() | unresolved}
    archive = approved.ApprovedDashboard(root, ids)
    checked = {path.name for path in (root / "statements").iterdir()}
    if checked != {f"{revision}.json" for _, _, revision in archive.revisions}:
        raise ValueError("Every statement file must belong to a release")
    print(
        f"Verified {len(archive.releases)} release(s), {len(archive.revisions)} immutable statements"
    )


def write_release(root, entries, source, ref):
    rows = []
    items = {}
    for row, body in entries:
        approved.validate_statement(body, row)
        revision = row["revision"]
        items[revision] = body
        rows.append(row)
    if (
        len(rows) != len(approved.SCOPES)
        or {(r["prime"], r["view"]) for r in rows} != approved.SCOPES
    ):
        raise ValueError("Capture requires exactly one statement for every prime and view")
    unchanged = [(row["prime"], row["view"], row["revision"]) for row in rows]
    old, commits = None, {}
    if (root / "current.json").exists():
        old, _ = approved.release_pointer(root)
        previous = approved.release_manifest(root, old["release"])
        if unchanged == [
            (row["prime"], row["view"], row["revision"]) for row in previous["statements"]
        ]:
            print("All statements already match the active release")
            return
        commits = merged_ids(root, ref, (path.stem for path in (root / "releases").glob("*.json")))
    body = approved.json_bytes(
        {
            "schema_version": approved.RELEASE_SCHEMA,
            "year": candidates.YEAR,
            "source": source,
            "statements": rows,
        }
    )
    key = approved.sha256(body)
    for folder in ("releases", "statements"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for revision, statement in items.items():
        path = root / "statements" / f"{revision}.json"
        if path.exists() and path.read_bytes() != statement:
            raise ValueError(f"Existing statement checksum differs: {revision}")
        if not path.exists():
            path.write_bytes(statement)
    (root / "releases" / f"{key}.json").write_bytes(body)
    (root / "current.json").write_bytes(
        approved.json_bytes(
            {
                "release": key,
                "baseline": old["baseline"] if old else key,
                "commits": commits,
            }
        )
    )
    print(f"Staged {key}")


def baseline(directory):
    for prime, view in sorted(approved.SCOPES):
        name = f"{prime}.{view}"
        metadata = json.loads((directory / f"{name}.meta").read_bytes())
        yield metadata, (directory / f"{name}.json").read_bytes()


def retained_statements(root, scopes):
    """Reuse complete, immutable views from the current approved release."""
    if not scopes <= approved.SCOPES:
        raise ValueError("Unknown statement scope to retain")
    if not scopes:
        return
    pointer, _ = approved.release_pointer(root)
    manifest = approved.release_manifest(root, pointer["release"])
    for row in manifest["statements"]:
        if (row["prime"], row["view"]) in scopes:
            yield row, (root / "statements" / f"{row['revision']}.json").read_bytes()


def grove_cash_with_approved_income(cash, income):
    """Show income as a memo on the direct cash-flow statement at matching cutoffs."""
    cash_meta, cash_body = cash
    income_meta, income_body = income
    report = approved.validate_statement(cash_body, cash_meta)
    income_report = approved.validate_statement(income_body, income_meta)
    if (cash_meta["prime"], cash_meta["view"], income_meta["prime"], income_meta["view"]) != (
        "grove",
        "cash-flow",
        "grove",
        "income",
    ):
        raise ValueError("Grove net income memo requires Grove cash flow and income")
    memo = next(line for line in report["lines"] if line["id"] == "net-income")
    if any(
        term["id"] == memo["id"]
        for line in report["lines"]
        for term in (line.get("components") or [])
    ):
        raise ValueError("Grove net income memo cannot change cash-flow totals")
    income_line = next(
        line for line in income_report["lines"] if line["id"] == "statement.net_income"
    )
    income_cutoffs = {p["key"]: p["actual_cutoff"] for p in income_report["periods"]}
    cells = []
    for period in report["periods"]:
        month = period["key"]
        cutoff = period["actual_cutoff"]
        current = memo["values"][month]
        source = income_line["values"][month]
        if (
            cutoff
            and cutoff == income_cutoffs[month]
            and amount(source) is not None
            and source["status"] in {"available", "partial"}
        ):
            memo["values"][month] = {
                **source,
                "source_ref": period["revision"],
                "source_paths": [*source["source_paths"], income_meta["revision"]],
                "reason": "Memo from the approved Grove income statement at the same cutoff",
            }
            if period["stale"] and source["status"] == "available":
                memo["values"][month].update(
                    status="partial", value=None, known_value=source["value"]
                )
        elif current["status"] != "future":
            memo["values"][month] = inactive("Approved Grove income at this cutoff is unavailable")
        cell = memo["values"][month]
        if period["state"] != "future" and cell.get("applicability") != "not_applicable":
            cells.append(cell)
    memo["label"] = "Net income (memo)"
    memo["total"] = combine(cells) if cells else inactive("No matching approved income periods")
    report["source_note"] += (
        " Net income is a memo from the pinned income statement at matching cutoffs."
    )
    report.pop("report_hash", None)
    report["report_hash"] = digest(report)
    revision, compressed = candidates.project(
        report, "grove", cash_meta["year"], "cash-flow", date.fromisoformat(cash_meta["as_of"])
    )
    return {**cash_meta, "revision": revision}, gzip.decompress(compressed)


def grove_income_with_merkl(income, replay_path, replay):
    """Split claims out of frozen Grove Aave income using the reviewed aToken replay."""
    meta, body = income
    report = approved.validate_statement(body, meta)
    if (meta["prime"], meta["view"]) != ("grove", "income"):
        raise ValueError("Merkl split requires approved Grove income")
    if replay.get("status") != "production_component_replay_complete":
        raise ValueError("Merkl split requires a complete production replay")

    venue_ids = {"E1": "aave.horizon_rlusd", "E3": "aave.eth_rlusd"}
    lines = {line["id"]: line for line in report["lines"]}
    periods = {period["key"]: period for period in report["periods"]}
    aave = lines["reference.income.L7.fam.Aave v3"]
    rewards = lines["statement.family.allocation_rewards"]
    changed = {}
    seen = set()
    for entry in replay["results"]:
        venue = entry["venue"]
        if entry["prime"] != "grove" or venue not in venue_ids:
            continue
        month = entry["month"]
        amount_received = Decimal(entry["new"]["external_revenue"])
        if amount_received == 0:
            continue
        period = periods[month]
        source = period["revision"]
        split_key = month, venue
        if (
            split_key in seen
            or amount_received < 0
            or entry["chain"] != "ethereum"
            or entry["old"]["external_revenue"] != entry["new"]["external_revenue"]
            or period["state"] != "complete"
            or period["stale"]
            or not report["source_manifest"][source].get("accounting_reference")
        ):
            raise ValueError(f"Unexpected Grove Merkl evidence for {month} {venue}")
        seen.add(split_key)
        investment = lines[f"investment.{venue_ids[venue]}"]
        reward = lines[f"rewards.lending.{venue_ids[venue]}"]
        gross = investment["values"][month]
        receipt = reward["values"][month]
        if (
            gross["status"] != "available"
            or gross["source_ref"] != source
            or amount(gross) != Decimal(entry["new"]["revenue"]).quantize(Decimal("0.01"))
            or amount(gross) < amount_received
            or receipt.get("applicability") != "not_applicable"
        ):
            raise ValueError(f"Approved Grove Aave figures do not match {month} {venue}")
        proof = f"{replay_path}#{month}-{venue}"
        with localcontext() as ctx:
            ctx.prec = 100
            gross["value"] = str(amount(gross) - amount_received)
        gross["source_paths"] = sorted({*gross["source_paths"], proof})
        reward["values"][month] = {
            **known(amount_received, recognition="receipt", refs=[proof]),
            "source_ref": source,
        }
        changed[investment["id"]] = investment
        changed[reward["id"]] = reward

    if not seen:
        raise ValueError("No matching Grove Merkl receipts found")
    for month in sorted({month for month, _ in seen}):
        period = periods[month]
        aave_cell = aave["values"][month]
        reward_cell = rewards["values"][month]
        if (
            aave_cell["status"] != "available"
            or aave_cell["source_ref"] != period["revision"]
            or reward_cell.get("applicability") != "not_applicable"
        ):
            raise ValueError(f"Unexpected Grove subtotal status for {month}")
        receipts = [
            lines[f"rewards.lending.{venue_ids[venue]}"]["values"][month]
            for venue in venue_ids
            if (month, venue) in seen
        ]
        new_rewards = combine(receipts)
        new_rewards["source_ref"] = period["revision"]
        rewards["values"][month] = new_rewards
        with localcontext() as ctx:
            ctx.prec = 100
            aave_cell["value"] = str(amount(aave_cell) - amount(new_rewards))
        aave_cell["source_paths"] = sorted(
            {*aave_cell["source_paths"], *new_rewards["source_paths"]}
        )

    changed.update({aave["id"]: aave, rewards["id"]: rewards})
    for line in changed.values():
        cells = [
            line["values"][period["key"]]
            for period in report["periods"]
            if period["state"] != "future"
            and (
                "totals_through" not in report
                or (
                    report["totals_through"]
                    and period["expected_cutoff"] <= report["totals_through"]
                )
            )
            and line["values"][period["key"]].get("applicability") != "not_applicable"
        ]
        line["total"] = combine(cells) if cells else inactive("No applicable elapsed period")
    layout = report["statement_rows"]
    displayed = {row["metric_id"] for row in layout}
    position = next(i for i, row in enumerate(layout) if row["id"] == "funding")
    layout[position:position] = grove_reward_layout(report["lines"], displayed)
    report.pop("report_hash")
    report["report_hash"] = digest(report)
    revision, compressed = candidates.project(
        report, "grove", meta["year"], "income", date.fromisoformat(meta["as_of"])
    )
    return {**meta, "revision": revision}, gzip.decompress(compressed)


def stage_grove_merkl(root, base):
    path = "reconciliation/2026-01_to_2026-09/atoken-replay.json"
    replay = json.loads(git("show", f"{base}:{path}"))
    scope = {("grove", "income")}
    (income,) = retained_statements(root, scope)
    entries = [
        *retained_statements(root, approved.SCOPES - scope),
        grove_income_with_merkl(income, path, replay),
    ]
    entries.sort(key=lambda entry: (entry[0]["prime"], entry[0]["view"]))
    write_release(root, entries, "Approved Grove income split using the aToken replay", base)


def with_sheet_layout(entry, spark_income):
    """An approved statement in the Sheet layout: the same figures, re-projected under its own revision."""
    meta, body = entry
    report = approved.validate_statement(body, meta)
    statement_layout.apply(meta["view"], meta["prime"], report)
    if (meta["prime"], meta["view"]) == ("spark", "cash-flow"):
        statement_layout.match_savings_coverage(report, spark_income)
    revision, compressed = candidates.project(
        report, meta["prime"], meta["year"], meta["view"], date.fromisoformat(meta["as_of"])
    )
    return {**meta, "revision": revision}, gzip.decompress(compressed)


def stage_layout(root, base):
    retained = list(retained_statements(root, approved.SCOPES))
    spark_income = next(approved.validate_statement(body, meta) for meta, body in retained
                        if (meta["prime"], meta["view"]) == ("spark", "income"))
    entries = [with_sheet_layout(entry, spark_income) for entry in retained]
    entries.sort(key=lambda entry: (entry[0]["prime"], entry[0]["view"]))
    write_release(
        root,
        entries,
        "Approved statements in the Sheet layout of 22 Dec 2026 (accounting-reference 505f039)",
        base,
    )


def stage_entries(entries, retained):
    statements = {}
    for row, body in entries:
        scope = row["prime"], row["view"]
        if scope in statements:
            raise ValueError(f"Duplicate dashboard statement scope: {scope}")
        statements[scope] = row, body
    if ("grove", "income") in retained and ("grove", "cash-flow") not in retained:
        statements["grove", "cash-flow"] = grove_cash_with_approved_income(
            statements["grove", "cash-flow"], statements["grove", "income"]
        )
    return [statements[key] for key in sorted(statements)]


def parse_scope(value):
    prime, _, view = value.partition(":")
    if (prime, view) not in approved.SCOPES:
        raise argparse.ArgumentTypeError("Use a supported prime:view statement scope")
    return prime, view


def candidate_snapshot(scopes=approved.SCOPES):
    from settle.store.db import connect

    with connect(autocommit=False) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for prime, view in sorted(scopes):
            latest = candidates.read(conn, prime, candidates.YEAR, view)
            if latest is None:
                raise ValueError(f"Missing candidate: {prime} {view}")
            row = candidates.read(conn, prime, candidates.YEAR, view, latest["revision"])
            yield (
                {
                    "prime": prime,
                    "view": view,
                    "year": candidates.YEAR,
                    "as_of": str(row["as_of"]),
                    "revision": row["revision"],
                    "published_at": str(row["published_at"]),
                    "candidate_inputs": latest["inputs"],
                },
                gzip.decompress(row["body_gzip"]),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("verify")
    check.add_argument("--base")
    capture = commands.add_parser("baseline")
    capture.add_argument("directory", type=Path)
    capture.add_argument("--source", required=True)
    release = commands.add_parser("stage")
    release.add_argument("--base", default="origin/main")
    release.add_argument(
        "--retain",
        type=parse_scope,
        action="append",
        default=[],
        metavar="PRIME:VIEW",
        help="Keep a statement at its current approved revision instead of staging a candidate.",
    )
    merkl = commands.add_parser("stage-grove-merkl")
    merkl.add_argument("--base", default="origin/main")
    layout = commands.add_parser("stage-layout")
    layout.add_argument("--base", default="origin/main")
    rollback = commands.add_parser("rollback")
    rollback.add_argument("release")
    rollback.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    root = approved.ROOT
    if args.command == "baseline":
        if (root / "current.json").exists():
            raise ValueError("Baseline already exists")
        write_release(root, baseline(args.directory), args.source, "HEAD")
    elif args.command == "stage":
        if not (root / "current.json").exists():
            raise ValueError("Establish the reviewed production baseline first")
        retained = set(args.retain)
        source = "retained reporting worker candidates"
        if retained:
            source += "; previous approved statements retained for " + ", ".join(
                f"{prime}:{view}" for prime, view in sorted(retained)
            )
        entries = chain(
            retained_statements(root, retained), candidate_snapshot(approved.SCOPES - retained)
        )
        write_release(
            root,
            stage_entries(entries, retained),
            source,
            args.base,
        )
    elif args.command == "stage-grove-merkl":
        stage_grove_merkl(root, args.base)
    elif args.command == "stage-layout":
        stage_layout(root, args.base)
    elif args.command == "rollback":
        pointer, _ = approved.release_pointer(root)
        pointer["commits"] = merged_ids(
            root, args.base, (path.stem for path in (root / "releases").glob("*.json"))
        )
        approved.release_manifest(root, args.release)
        pointer["release"] = args.release
        (root / "current.json").write_bytes(approved.json_bytes(pointer))
    else:
        verify(root, args.base)


if __name__ == "__main__":
    main()
