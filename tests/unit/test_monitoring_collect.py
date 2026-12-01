from datetime import date
from types import SimpleNamespace

from settle.monitoring import collect as module


def test_collect_self_transfer_dedup_empty_wallet_and_independent_balances(monkeypatch):
    wallet, token = "0x" + "11" * 20, "0x" + "22" * 20
    monkeypatch.setattr(
        module, "configuration", lambda p: ({"addresses": {"ethereum": {"alm": wallet}}}, "config")
    )
    monkeypatch.setattr(module, "cash_tokens", lambda d: {"ethereum": {token}})
    monkeypatch.setattr(module, "pin", lambda c, d: {"block": d.day, "hash": "hash"})
    row = SimpleNamespace(
        topic0=module.TRANSFER,
        topic1="0x" + wallet[2:].zfill(64),
        topic2="0x" + wallet[2:].zfill(64),
        topic3=None,
        transaction_hash="tx",
        address=token,
        data="0x64",
        block_number=2,
        log_index=1,
    )
    monkeypatch.setattr(
        module.hypersync,
        "query_logs",
        lambda *a, **k: SimpleNamespace(rows=[row, row], archive_height=100),
    )
    monkeypatch.setattr(module, "call", lambda *a: {"hash": "hash"})
    reads = []

    def balance(c, t, w, pin):
        reads.append((c, t, w, pin["block"]))
        return "500"

    monkeypatch.setattr(module, "balance", balance)
    result = module.collect("grove", date(2026, 11, 2))
    assert result["complete"] and len(result["events"]) == 1
    assert result["cash"][0]["net_transfers_raw"] == "0"
    assert len(reads) == 2


def test_missing_chain_is_not_a_zero_activity_pass(monkeypatch):
    monkeypatch.setattr(
        module,
        "configuration",
        lambda p: ({"addresses": {"ethereum": {"alm": "wallet"}}}, "config"),
    )
    monkeypatch.setattr(module, "cash_tokens", lambda d: {})

    def fail(*a):
        raise ValueError("private RPC URL")

    monkeypatch.setattr(module, "pin", fail)
    result = module.collect("grove", date(2026, 11, 2))
    assert not result["complete"]
    assert result["errors"] == [{"chain": "ethereum", "error_type": "ValueError"}]


def test_missing_balance_does_not_become_zero(monkeypatch):
    from settle.monitoring.checks import evaluate

    row = {"identity": "row", "opening_raw": None, "closing_raw": None, "net_transfers_raw": "0"}
    result = evaluate(
        {"wallets": {"ethereum": ["wallet"]}, "complete": True, "events": [], "cash": [row]}, {}
    )
    assert result["cash"]["status"] == "unavailable"
