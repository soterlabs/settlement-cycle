"""settle-api access control (src/settle/api/auth.py): every route but /healthz
needs SETTLE_API_TOKEN; no token configured means fail closed."""

from __future__ import annotations

import base64

import pytest

pytest.importorskip("fastapi", reason="settle-api tests need the `api` extra (pip install -e '.[api,dev]')")
from fastapi.testclient import TestClient

from settle.api.app import create_app
from settle.api.auth import Throttle

TOKEN = "test-token-0123456789"
GATED = ["/v1/runs", "/v1/revenue/status", "/v3/reporting/statements?prime=spark&year=2026",
         "/v1/monitoring/spark/at/2026-11-30", "/docs", "/redoc", "/openapi.json"]


class _Reader:
    def health(self):
        return {"db": "ok", "latest_run": {"run_id": "r1"}}

    def runs(self, *, kind, limit):
        return [{"run_id": "r1", "kind": "tmf_history"}]


def _client(monkeypatch: pytest.MonkeyPatch, token: str | None = TOKEN) -> TestClient:
    monkeypatch.delenv("SETTLE_API_OPEN", raising=False)
    if token is None:
        monkeypatch.delenv("SETTLE_API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("SETTLE_API_TOKEN", token)
    return TestClient(create_app(_Reader()))


def _bearer(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("path", GATED)
def test_anonymous_requests_are_refused(monkeypatch, path):
    r = _client(monkeypatch).get(path)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Basic")
    assert r.headers["cache-control"] == "no-store"
    assert "runs" not in r.text and "openapi" not in r.text


def test_bearer_token_opens_routes_and_docs(monkeypatch):
    c = _client(monkeypatch)
    r = c.get("/v1/runs", headers=_bearer())
    assert r.status_code == 200 and r.json()["runs"][0]["run_id"] == "r1"
    # no shared cache may keep an authenticated response
    assert r.headers["cache-control"] == "private, max-age=60"
    assert c.get("/openapi.json", headers=_bearer()).status_code == 200
    assert c.get("/docs", headers=_bearer()).status_code == 200


def test_basic_auth_password_is_the_token(monkeypatch):
    c = _client(monkeypatch)
    good = base64.b64encode(f"anyone:{TOKEN}".encode()).decode()
    bad = base64.b64encode(b"anyone:wrong").decode()
    assert c.get("/v1/runs", headers={"Authorization": f"Basic {good}"}).status_code == 200
    assert c.get("/v1/runs", headers={"Authorization": f"Basic {bad}"}).status_code == 401
    assert c.get("/v1/runs", headers={"Authorization": "Basic !!!"}).status_code == 401


def test_wrong_or_malformed_tokens_are_refused(monkeypatch):
    c = _client(monkeypatch)
    for headers in (_bearer("wrong"), _bearer(TOKEN + "x"), {"Authorization": TOKEN},
                    {"Authorization": "Bearer "}, {"X-Api-Key": TOKEN}):
        assert c.get("/v1/runs", headers=headers).status_code == 401, headers


def test_healthz_stays_open_but_says_less_to_anonymous_callers(monkeypatch):
    c = _client(monkeypatch)
    anon = c.get("/healthz")
    assert anon.status_code == 200 and anon.json() == {"status": "ok"}
    full = c.get("/healthz", headers=_bearer()).json()
    assert full["status"] == "ok" and full["latest_run"] == {"run_id": "r1"} and "version" in full


def test_fails_closed_without_a_token(monkeypatch):
    c = _client(monkeypatch, token=None)
    assert c.get("/healthz").status_code == 200
    r = c.get("/v1/runs", headers=_bearer())
    assert r.status_code == 503 and "SETTLE_API_TOKEN" in r.json()["detail"]
    assert c.get("/openapi.json").status_code == 503


def test_open_flag_serves_without_a_token(monkeypatch):
    monkeypatch.setenv("SETTLE_API_OPEN", "1")
    monkeypatch.delenv("SETTLE_API_TOKEN", raising=False)
    c = TestClient(create_app(_Reader()))
    assert c.get("/v1/runs").status_code == 200
    assert c.get("/openapi.json").status_code == 200


def test_repeated_failures_are_throttled_per_client(monkeypatch):
    c = _client(monkeypatch)
    attacker = {"X-Forwarded-For": "203.0.113.9", **_bearer("guess")}
    for _ in range(10):
        assert c.get("/v1/runs", headers=attacker).status_code == 401
    # locked out, even with the right token, until the window clears
    blocked = c.get("/v1/runs", headers={"X-Forwarded-For": "203.0.113.9", **_bearer()})
    assert blocked.status_code == 429
    # other clients are unaffected
    other = c.get("/v1/runs", headers={"X-Forwarded-For": "198.51.100.7", **_bearer()})
    assert other.status_code == 200


def test_a_spoofed_forwarded_for_does_not_reset_the_lockout(monkeypatch):
    # Railway's edge appends the caller; whatever the client sends sits to the left.
    c = _client(monkeypatch)
    for _ in range(10):
        c.get("/v1/runs", headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.9", **_bearer("guess")})
    r = c.get("/v1/runs", headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.9", **_bearer()})
    assert r.status_code == 429


def test_client_ip_falls_back_to_x_real_ip(monkeypatch):
    c = _client(monkeypatch)
    for _ in range(10):
        c.get("/v1/runs", headers={"X-Real-IP": "203.0.113.11", **_bearer("guess")})
    assert c.get("/v1/runs", headers={"X-Real-IP": "203.0.113.11", **_bearer()}).status_code == 429


def test_anonymous_requests_without_credentials_do_not_count_as_failures(monkeypatch):
    c = _client(monkeypatch)
    for _ in range(20):
        c.get("/v1/runs", headers={"X-Forwarded-For": "203.0.113.10"})
    assert c.get("/v1/runs", headers={"X-Forwarded-For": "203.0.113.10", **_bearer()}).status_code == 200


def test_throttle_window_expires():
    t = Throttle(limit=2, window_s=600)
    t.fail("a", now=0)
    t.fail("a", now=1)
    assert t.blocked("a", now=2)
    assert not t.blocked("a", now=602)
    assert not t.blocked("b", now=2)


def test_cors_preflight_is_answered_without_a_token(monkeypatch):
    r = _client(monkeypatch).options("/v1/runs", headers={
        "Origin": "https://report.soterlabs.com", "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 200
