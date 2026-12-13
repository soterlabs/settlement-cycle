import hashlib
import json
from pathlib import Path

from settle.revenue.spark_indexed_replay import monthly


def test_spark_lending_is_native_replay_only():
    root = Path(__file__).resolve().parents[2]
    path = root / "reconciliation/2026-01_to_2026-09/atoken-replay.json"
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    rows = json.loads(raw)["results"]
    for row in rows:
        if row["prime"] != "spark" or row["venue"] not in {"S1", "S3", "S4"}:
            continue
        if row["month"] > "2026-08":
            continue
        data = monthly(row["flows"][-1]["block_date"])[row["venue"]]
        assert data["sha256"] == sha
        assert data["value"] == row["new"]["actual_revenue"]
        assert data["closing"] == row["closing_block"]
        assert data["opening"] == row["opening_block"]
    assert monthly("2026-03-15") is None
    assert monthly("2026-09-30") is None
