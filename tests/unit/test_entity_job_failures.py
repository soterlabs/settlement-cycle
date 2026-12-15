from datetime import date

from settle.extract.input_cache import InputCacheError
from settle.revenue.entity.job import failure_status, redact


def test_unfinalized_newest_cutoff_is_deferred():
    exc = InputCacheError("ethereum: block 26900000 is outside finalized input coverage")
    assert failure_status(exc, date(2026, 12, 14), date(2026, 12, 14)) == "deferred"


def test_unfinalized_older_cutoff_still_fails():
    exc = InputCacheError("ethereum: block 26000000 is outside finalized input coverage")
    assert failure_status(exc, date(2026, 11, 30), date(2026, 12, 14)) == "failed"


def test_other_errors_on_newest_cutoff_fail():
    assert failure_status(ValueError("x"), date(2026, 12, 14), date(2026, 12, 14)) == "failed"


def test_redact_removes_credentialed_endpoints():
    text = (
        "HTTPError for https://eth-mainnet.example/v2/SECRET and "
        "postgresql://user:pw@host:5432/db (wss://ws.example/key)"
    )
    out = redact(text)
    assert "SECRET" not in out and "pw@" not in out and "/key" not in out
    assert out.startswith("HTTPError for <url> and <url>")
