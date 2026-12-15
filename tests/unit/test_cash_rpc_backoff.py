import pytest
import requests

from settle.revenue.cash_flow import collector


class Response:
    def __init__(self, status, body):
        self.status_code, self.body, self.ok = status, body, 200 <= status < 300

    def json(self):
        if self.body is None:
            raise ValueError("not json")
        return self.body


def scripted(monkeypatch, responses):
    calls = []

    def post(url, json, timeout):
        calls.append(json["method"])
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setenv("ETH_RPC", "https://rpc.invalid/key")
    monkeypatch.setattr(collector.requests, "post", post)
    return calls


THROTTLED = Response(429, {"error": {"code": 429, "message": "Your app has exceeded its compute units per second capacity."}})


def test_throttling_backs_off_then_succeeds(monkeypatch):
    calls = scripted(monkeypatch, [THROTTLED] * 4 + [Response(200, {"result": "0x1"})])
    sleeps = []
    assert collector.rpc("ethereum", "eth_blockNumber", [], sleep=sleeps.append) == "0x1"
    assert len(calls) == 5 and len(sleeps) == 4
    assert all(b > a for a, b in zip(sleeps, sleeps[1:]))


def test_network_errors_back_off(monkeypatch):
    scripted(monkeypatch, [requests.ConnectionError("boom"), Response(200, {"result": "0x2"})])
    sleeps = []
    assert collector.rpc("ethereum", "eth_blockNumber", [], sleep=sleeps.append) == "0x2"
    assert len(sleeps) == 1


def test_persistent_throttling_gives_up_with_reason(monkeypatch):
    calls = scripted(monkeypatch, [THROTTLED] * collector.RPC_THROTTLED_ATTEMPTS)
    with pytest.raises(ValueError, match=r"unavailable \(ethereum eth_getTransactionReceipt: throttled\)"):
        collector.rpc("ethereum", "eth_getTransactionReceipt", ["0x"], sleep=lambda s: None)
    assert len(calls) == collector.RPC_THROTTLED_ATTEMPTS


def test_other_errors_fail_fast_without_sleeping(monkeypatch):
    calls = scripted(monkeypatch, [Response(400, {"error": {"code": -32602, "message": "invalid params"}})] * 3)
    sleeps = []
    with pytest.raises(ValueError, match=r"HTTP 400") as info:
        collector.rpc("ethereum", "eth_call", [], sleep=sleeps.append)
    assert len(calls) == collector.RPC_ATTEMPTS and not sleeps
    assert "rpc.invalid" not in str(info.value)


def test_throttling_hint_in_json_rpc_error(monkeypatch):
    scripted(monkeypatch, [Response(200, {"error": {"code": -32005, "message": "limit"}}), Response(200, {"result": "0x3"})])
    assert collector.rpc("ethereum", "eth_blockNumber", [], sleep=lambda s: None) == "0x3"


def test_network_errors_keep_the_short_attempt_budget(monkeypatch):
    calls = scripted(monkeypatch, [requests.Timeout("slow")] * collector.RPC_ATTEMPTS)
    sleeps = []
    with pytest.raises(ValueError, match=r"Timeout"):
        collector.rpc("ethereum", "eth_call", [], sleep=sleeps.append)
    assert len(calls) == collector.RPC_ATTEMPTS and len(sleeps) == collector.RPC_ATTEMPTS - 1
