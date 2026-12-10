"""Discovery must capture future patterns without inventing revenue or pricing."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from settle.extract.hypersync import LogRow
from settle.extract.input_cache import mark_fatal
from settle.extract.transfer_logs import TRANSFER_TOPIC0
from settle.revenue.entity import transaction_scan as scan
from settle.revenue.entity.scan_transactions import capture
from settle.revenue.spark_onchain import topic
from settle.revenue.verification import digest

OWNER, OTHER, PEER = ["0x" + x * 40 for x in ("1", "2", "3")]
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
AUSD = "0x00000000efe302beaa2b3e6e1b18d08d69a9012a"
UNKNOWN = "0x" + "4" * 40
START, END = date(2026, 9, 1), date(2026, 9, 30)


def fixture():
    config = dict(
        prime="grove",
        revision="reviewed-scope",
        wallets={"ethereum": {OWNER: {}, OTHER: {}}},
        tokens={
            "ethereum": {
                USDC: dict(symbol="USDC", decimals=6, cash=True),
                AUSD: dict(symbol="AUSD", decimals=6, cash=False),
            }
        },
        venues=[],
        income_payers=[],
    )
    pins = dict(opening=dict(block=10), closing=dict(block=20))
    rows = []
    chains = dict(ethereum=dict(status="available", pins=pins, logs=rows))
    return config, chains, rows


def transfer(n, token, raw, sender=PEER, receiver=OWNER, tx="a", month=9):
    return LogRow(
        block_number=11,
        log_index=n,
        block_time=int(datetime(2026, month, 7, tzinfo=UTC).timestamp()),
        address=token,
        topic0=TRANSFER_TOPIC0,
        topic1=topic(sender),
        topic2=topic(receiver),
        topic3=None,
        data="0x" + f"{raw:064x}",
        transaction_hash="0x" + tx * 64,
    )


def test_swap_result_is_exact_but_diagnostic_and_never_approved_income():
    config, chains, rows = fixture()
    rows.extend([transfer(1, USDC, 100010000, OWNER, PEER), transfer(2, AUSD, 100000000)])
    result = scan.analyze(config, START, END, chains)
    candidate = result["candidates"][0]
    assert candidate["proposed_result_at_par"] == "-0.01"
    assert "cash_allocation_exchange" in candidate["tags"]
    assert candidate["review_required"] and candidate["posting_authorized"] is False
    assert result["summary"]["financial_postings"] == 0
    assert scan.validate(result) is result


def test_duplicate_query_matches_and_internal_movements_do_not_create_candidates():
    config, chains, rows = fixture()
    r = transfer(1, USDC, 10**6, OWNER, OTHER)
    rows.extend([r, r])
    result = scan.analyze(config, START, END, chains)
    assert len(result["events"]) == 1 and result["events"][0]["internal"]
    assert result["candidates"] == []


def test_unknown_token_is_captured_without_assuming_decimals_or_dollars():
    config, chains, rows = fixture()
    rows.append(transfer(1, UNKNOWN, 123456789))
    result = scan.analyze(config, START, END, chains)
    r = result["events"][0]
    assert r["quantity_raw"] == "123456789" and r["quantity"] is None
    assert result["candidates"][0]["proposed_result_at_par"] is None
    assert "unregistered_token" in result["candidates"][0]["tags"]


@pytest.mark.parametrize("kind", ["nft", "unknown", "mixed_cash"])
def test_extra_legs_prevent_an_unambiguous_conversion_result(kind):
    config, chains, rows = fixture()
    rows.extend([transfer(1, USDC, 100010000, OWNER, PEER), transfer(2, AUSD, 100000000)])
    r = transfer(3, UNKNOWN if kind != "mixed_cash" else USDC, 1)
    if kind == "nft":
        r = replace(r, topic3="0x" + f"{7:064x}", data="0x")
    rows.append(r)
    result = scan.analyze(config, START, END, chains)
    assert result["candidates"][0]["proposed_result_at_par"] is None
    if kind == "nft":
        assert result["events"][-1]["quantity_raw"] is None


def test_future_funding_receipts_are_discovered_without_fixed_amounts_or_tx_ids():
    config, chains, rows = fixture()
    rows.append(transfer(1, USDC, 185000 * 10**6, tx="a"))
    pairs = {("ethereum", PEER, OWNER, USDC)}
    first = scan.analyze(config, START, END, chains, capital_pairs=pairs)
    rows[:] = [transfer(2, USDC, 225000 * 10**6, tx="b", month=10)]
    second = scan.analyze(
        config, date(2026, 10, 1), date(2026, 10, 31), chains, capital_pairs=pairs
    )
    for result in (first, second):
        assert "known_funding_counterparty_receipt" in result["candidates"][0]["tags"]
        assert not result["candidates"][0]["posting_authorized"]
    assert second["events"][0]["quantity"] == "225000"


def test_issuer_distributions_and_cross_chain_funding_remain_distinct():
    from settle.normalize.allocation_paxos import WALLET

    config, chains, rows = fixture()
    config["income_payers"] = [dict(chain="ethereum", payer=PEER, token=AUSD)]
    rows.extend(
        [
            transfer(1, AUSD, 5 * 10**6, tx="a"),
            transfer(2, USDC, 100 * 10**6, OWNER, WALLET, tx="b"),
        ]
    )
    result = scan.analyze(config, START, END, chains)
    assert "configured_distribution_receipt" in result["candidates"][0]["tags"]
    assert "paxos_cross_chain_funding" in result["candidates"][1]["tags"]
    assert all(c["proposed_result_at_par"] is None for c in result["candidates"])


@pytest.mark.parametrize("broken", ["block", "date", "owner", "conflicting_duplicate"])
def test_unpinned_unowned_or_conflicting_evidence_fails(broken):
    config, chains, rows = fixture()
    r = transfer(1, USDC, 1)
    if broken == "block":
        r = replace(r, block_number=21)
    elif broken == "date":
        r = replace(r, block_time=int(datetime(2026, 10, 1, tzinfo=UTC).timestamp()))
    elif broken == "owner":
        r = replace(r, topic2=topic(PEER))
    else:
        rows.append(replace(r, data="0x" + f"{2:064x}"))
    rows.append(r)
    with pytest.raises(ValueError):
        scan.analyze(config, START, END, chains)


def test_missing_chain_and_malformed_transfer_are_not_certified_as_zero():
    config, chains, rows = fixture()
    config["wallets"]["base"] = {OWNER: {}}
    config["tokens"]["base"] = {}
    rows.append(replace(transfer(1, USDC, 1), data="0x1234"))
    result = scan.analyze(config, START, END, chains)
    assert result["summary"]["status"] == "partial"
    assert result["summary"]["missing_chains"] == ["base"]
    assert len(result["summary"]["unsupported_events"]) == 1
    assert result["events"][0]["quantity_raw"] is None


def test_hash_tampering_or_authorized_posting_is_rejected():
    config, chains, rows = fixture()
    rows.append(transfer(1, USDC, 1))
    result = scan.analyze(config, START, END, chains)
    changed = deepcopy(result)
    changed["events"][0]["quantity"] = "100"
    with pytest.raises(ValueError, match="hash"):
        scan.validate(changed)
    result["candidates"][0]["posting_authorized"] = True
    result["evidence_hash"] = digest({k: v for k, v in result.items() if k != "evidence_hash"})
    with pytest.raises(ValueError, match="unapproved"):
        scan.validate(result)


def test_collect_covers_all_token_contracts_and_scrubs_provider_failures(monkeypatch):
    config, chains, _rows = fixture()
    pins = chains["ethereum"]["pins"]
    monkeypatch.setattr(scan, "boundaries", lambda *args: pins)

    def fetch(chain, selections, lo, hi, **kwargs):
        assert all("address" not in s for s in selections)
        assert (lo, hi) == (11, 20)
        raise ValueError("secret-provider-url-must-not-be-recorded")

    monkeypatch.setattr(scan, "fetch_logs", fetch)
    result = scan.collect(config, END)
    assert result["summary"]["status"] == "partial"
    assert "secret-provider" not in str(result)
    assert result["chains"]["ethereum"]["error_type"] == "ValueError"


def test_swallowed_fatal_input_cache_error_still_aborts_finalized_scan(monkeypatch):
    config, chains, _ = fixture()
    monkeypatch.setattr(scan, "boundaries", lambda *args: chains["ethereum"]["pins"])

    def failed(*args, **kwargs):
        error = ValueError("fatal primitive persistence failure")
        mark_fatal(error)
        raise error

    monkeypatch.setattr(scan, "fetch_logs", failed)
    with pytest.raises(ValueError, match="fatal primitive"):
        capture(config, END, as_of=END)


def test_cash_vault_shares_are_never_priced_at_one_dollar_in_conversion_diagnostics():
    config, chains, rows = fixture()
    susds = "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd"
    config["tokens"]["ethereum"][susds] = dict(
        symbol="sUSDS", decimals=18, cash=True, cash_vault=True
    )
    rows.extend([transfer(1, susds, 100 * 10**18, OWNER, PEER), transfer(2, AUSD, 100 * 10**6)])
    report = scan.analyze(config, START, END, chains)
    assert report["candidates"][0]["proposed_result_at_par"] is None


def test_same_transaction_hash_cannot_join_different_blocks():
    config, chains, rows = fixture()
    rows.extend(
        [transfer(1, USDC, 100, OWNER, PEER), replace(transfer(2, AUSD, 100), block_number=12)]
    )
    with pytest.raises(ValueError, match="transaction identity"):
        scan.analyze(config, START, END, chains)


@pytest.mark.parametrize("bad_scope", ["empty_wallets", "reversed_blocks", "negative_block"])
def test_invalid_scope_cannot_trigger_a_global_or_unbounded_scan(monkeypatch, bad_scope):
    config, chains, _ = fixture()
    pins = deepcopy(chains["ethereum"]["pins"])
    if bad_scope == "empty_wallets":
        config["wallets"]["ethereum"] = {}
    elif bad_scope == "reversed_blocks":
        pins["opening"]["block"] = 21
    else:
        pins["opening"]["block"] = -1
    monkeypatch.setattr(scan, "boundaries", lambda *args: pins)
    monkeypatch.setattr(
        scan, "fetch_logs", lambda *a, **k: pytest.fail("Unsafe query reached provider")
    )
    report = scan.collect(config, END)
    assert report["summary"]["status"] == "partial"
    assert report["summary"]["missing_chains"] == ["ethereum"]


def test_scanner_cli_runs_on_railway_without_a_git_checkout(monkeypatch, tmp_path):
    import sys

    from settle.revenue.entity import scan_transactions as cli

    config, chains, _ = fixture()
    report = scan.analyze(config, START, END, chains)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "a" * 40)
    monkeypatch.setenv("SETTLE_REQUIRE_POSTGRES", "1")
    monkeypatch.setattr(cli, "load", lambda *args: config)
    monkeypatch.setattr(cli, "load_dotenv", lambda *args: None)
    monkeypatch.setattr(cli, "capture", lambda *a, **k: report)
    monkeypatch.setattr(
        cli.subprocess, "check_output", lambda *a, **k: pytest.fail("Railway must not require .git")
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "scan",
            "--prime",
            "grove",
            "--from",
            "2026-09-01",
            "--to",
            "2026-09-30",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert (tmp_path / "2026-09-30.json.gz").exists()
