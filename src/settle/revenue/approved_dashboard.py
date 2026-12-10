"""Integrity checks and in-memory delivery for Git-approved statement releases."""

import gzip
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import httpx

from . import dashboard_publications as candidates
from .verification import PRIMES

ROOT = Path(__file__).resolve().parents[3] / "reporting-publications"
SCOPES = {(prime, view) for prime in PRIMES for view in candidates.VIEWS}
RELEASE_SCHEMA = "approved-dashboard-release.v1"
DIGEST = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def json_bytes(value):
    return (
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode()


def read_hash(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError("Invalid publication checksum")
    return value


def release_pointer(root):
    pointer = json.loads((root / "current.json").read_bytes())
    files = {path.stem for path in (root / "releases").glob("*.json")}
    active = read_hash(pointer["release"])
    baseline = read_hash(pointer["baseline"])
    unresolved = files - pointer["commits"].keys()
    if (
        active not in files
        or baseline not in files
        or not pointer["commits"].keys() <= files
        or len(unresolved) > 1
        or unresolved - {active}
        or not all(COMMIT.fullmatch(value) for value in pointer["commits"].values())
    ):
        raise ValueError("Invalid approved release index")
    return pointer, unresolved


def release_manifest(root, key):
    path = root / "releases" / f"{read_hash(key)}.json"
    body = path.read_bytes()
    if sha256(body) != key:
        raise ValueError(f"Release manifest checksum differs: {key}")
    manifest = json.loads(body)
    if manifest["schema_version"] != RELEASE_SCHEMA or manifest["year"] != candidates.YEAR:
        raise ValueError("Unsupported release manifest schema or year")
    scopes = [(row["prime"], row["view"]) for row in manifest["statements"]]
    if set(scopes) != SCOPES or len(scopes) != len(SCOPES):
        raise ValueError("Release must contain exactly one entry per dashboard scope")
    return manifest


def validate_statement(body, row):
    when = date.fromisoformat(row["as_of"])
    timestamp = datetime.fromisoformat(row["published_at"])
    if timestamp.utcoffset() is None or when.year != candidates.YEAR:
        raise ValueError("Invalid dashboard cutoff or publication time")
    if sha256(body) != read_hash(row["revision"]):
        raise ValueError(f"Invalid statement checksum for {row['prime']} {row['view']}")
    envelope = json.loads(body)
    if (
        envelope["schema_version"] != candidates.PROJECTION_VERSION
        or envelope["view"] != row["view"]
    ):
        raise ValueError("Invalid dashboard statement envelope")
    report = envelope["report"]
    candidates.project(report, row["prime"], candidates.YEAR, row["view"], when)
    if [period["key"] for period in report["periods"]] != [
        f"{candidates.YEAR}-{month:02d}" for month in range(1, 13)
    ]:
        raise ValueError("Invalid dashboard accounting periods")
    if len({line["id"] for line in report["lines"]}) != len(report["lines"]):
        raise ValueError("Duplicate dashboard line")
    return report


class ApprovedDashboard:
    def __init__(self, root, release_ids):
        pointer, _ = release_pointer(root)
        self.current = pointer["release"]
        self.revisions = {}
        self.releases = {}
        self.historical_cutoffs = {}
        for file in sorted((root / "releases").glob("*.json")):
            key = file.stem
            release_id = release_ids[key]
            if not COMMIT.fullmatch(release_id) or release_id in self.releases:
                raise ValueError("Release commits must identify exactly one manifest")
            manifest = release_manifest(root, key)
            scopes = {}
            for row in manifest["statements"]:
                scope = (row["prime"], row["view"])
                revision = read_hash(row["revision"])
                item = self.revisions.get((*scope, revision))
                if item is None:
                    body = (root / "statements" / f"{revision}.json").read_bytes()
                    validate_statement(body, row)
                    item = {**row, "body_gzip": gzip.compress(body, compresslevel=5, mtime=0)}
                    self.revisions[(*scope, revision)] = item
                elif (item["as_of"], item["published_at"]) != (row["as_of"], row["published_at"]):
                    raise ValueError("Immutable statement metadata changed")
                when = datetime.fromisoformat(row["published_at"])
                if key == pointer["baseline"]:
                    self.historical_cutoffs[scope] = when
                scopes[scope] = {**item, "release_revision": release_id}
            self.releases[release_id] = scopes
            if key == self.current:
                self.latest = scopes
        if not hasattr(self, "latest"):
            raise ValueError("Active release manifest is missing")

    def read(self, prime, view, revision):
        if revision is None:
            return self.latest.get((prime, view))
        if COMMIT.fullmatch(revision):
            return self.releases.get(revision, {}).get((prime, view))
        return self.revisions.get((prime, view, revision))

    def allow_historical(self, prime, view, row):
        cutoff = self.historical_cutoffs.get((prime, view))
        if cutoff is None or row["published_at"] > cutoff:
            return False
        return sha256(gzip.decompress(row["body_gzip"])) == row["revision"]


async def from_deployed_commit(root, deploy_commit):
    """Resolve release IDs once during API startup using the public GitHub repository."""
    if not COMMIT.fullmatch(deploy_commit):
        raise ValueError("Approved mode requires the full Railway commit SHA")
    pointer, unresolved = release_pointer(root)
    release_ids = dict(pointer["commits"])
    async with httpx.AsyncClient(
        base_url="https://api.github.com/repos/soterlabs/settlement-cycle",
        headers={"Accept": "application/vnd.github+json"},
        timeout=10,
    ) as client:
        comparison = await client.get(f"compare/{deploy_commit}...main")
        comparison.raise_for_status()
        if comparison.json()["status"] not in {"identical", "ahead"}:
            raise ValueError("Approved mode requires a deployment commit on main")
        for key in unresolved:
            path = root / "releases" / f"{key}.json"
            relative = f"reporting-publications/releases/{path.name}"
            response = await client.get(
                "commits", params={"sha": deploy_commit, "path": relative, "per_page": 1}
            )
            response.raise_for_status()
            (commit,) = response.json()
            release_id = commit["sha"]
            if not COMMIT.fullmatch(release_id):
                raise ValueError("Invalid release commit")
            blob = await client.get(
                f"contents/{quote(relative)}",
                params={"ref": release_id},
                headers={"Accept": "application/vnd.github.raw+json"},
            )
            blob.raise_for_status()
            if blob.content != path.read_bytes():
                raise ValueError("Packaged release differs from its Git commit")
            release_ids[path.stem] = release_id
    return ApprovedDashboard(root, release_ids)
