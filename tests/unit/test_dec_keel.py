from decimal import Decimal as D

from scripts.dec_entity_control import ROOT, run
from scripts.dec_keel import calculate


def test_local_keel_reconciliation(tmp_path):
    result = run("keel", calculate, tmp_path)
    assert len(result) == 9
    assert (tmp_path / "dec_keel_checks.csv").read_bytes() == (
        ROOT / "dec_keel_checks.csv"
    ).read_bytes()
    for r in result:
        assert abs(r["local BS"]) < D("0.01")
        assert abs(r["local CF"]) < D("0.01")
        assert abs(
            r["cash change"] - r["operating cash"] - r["investing cash"] - r["financing cash"]
        ) < D(".01")
