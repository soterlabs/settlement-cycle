from decimal import Decimal as D

from scripts.dec_entity_control import ROOT, run
from scripts.dec_skybase import calculate


def test_local_skybase_reconciliation(tmp_path):
    result = run("skybase", calculate, tmp_path)
    assert len(result) == 11
    assert (tmp_path / "dec_skybase_checks.csv").read_bytes() == (
        ROOT / "dec_skybase_checks.csv"
    ).read_bytes()
    for r in result:
        assert abs(r["local BS"]) < D("2")
        assert abs(r["local CF"]) < D("2")
        assert abs(
            r["cash change"] - r["operating cash"] - r["investing cash"] - r["financing cash"]
        ) < D(".01")
