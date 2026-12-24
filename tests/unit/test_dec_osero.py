from decimal import Decimal as D

from scripts.dec_entity_control import ROOT, run
from scripts.dec_osero import calculate


def test_local_osero_reconciliation(tmp_path):
    result = run("osero", calculate, tmp_path)
    assert len(result) == 5
    assert (tmp_path / "dec_osero_checks.csv").read_bytes() == (
        ROOT / "dec_osero_checks.csv"
    ).read_bytes()
    for r in result:
        assert abs(r["local BS"]) < D("3")
        assert abs(r["local CF"]) < D("3")
        assert abs(
            r["cash change"] - r["operating cash"] - r["investing cash"] - r["financing cash"]
        ) < D(".01")
