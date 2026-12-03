import importlib.util
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location(
    "cash_gaps", Path(__file__).parents[2] / "scripts/collect_spark_cash_gaps.py"
)
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)


@pytest.mark.parametrize(
    "results,status,value",
    [
        ([ValueError(), ValueError()], "unavailable", None),
        ([0, ValueError()], "partial", "0"),
        ([0, 0], "available", "0"),
    ],
)
def test_missing_reads_are_not_zero(results, status, value):
    registry = {"bsc": {"tokens": {"token": {"symbol": "USDC", "decimals": 18}}}}
    cfg = {"revision": "test", "wallets": {"bsc": ["a", "b"]}}
    with (
        patch.object(job, "boundary", return_value={"block": 1}),
        patch.object(job, "Reader") as cls,
    ):
        cls.return_value.code.return_value = "0x1"
        cls.return_value.number.return_value = 18
        cls.return_value.balance.side_effect = results
        cls.return_value.reads = []
        out = job.capture("bsc", date(2026, 9, 30), registry, cfg)
    assert out["status"] == status
    assert out["known_value"] == value
