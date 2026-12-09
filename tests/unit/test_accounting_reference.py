"""Generated accounting statements cannot be production inputs."""

from datetime import date
from importlib.resources import files

import pytest

from settle.revenue.entity.config import SUPPORTED, expenses, load
from settle.revenue.reporting_expenses import snapshot


@pytest.mark.parametrize("prime", SUPPORTED)
def test_no_reference_artifact_or_expense_overlay(prime):
    config = load(prime)
    assert "accounting_reference" not in config
    assert not files("settle.revenue.entity").joinpath("reference_data").is_dir()
    assert snapshot(prime, 2026)["snapshot"] == expenses(prime)


def test_historical_job_uses_the_chain_collector_instead_of_a_sheet(monkeypatch):
    from settle.revenue.entity import job

    def collect(*a, **k):
        raise RuntimeError("collector reached")

    monkeypatch.setattr(job.collector, "collect", collect)
    with pytest.raises(RuntimeError, match="collector reached"):
        job.refresh(None, "skybase", date(2026, 9, 30), "test", "/unused", dry_run=True)
