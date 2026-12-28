"""A standing grant and ordinary proxy budgets are independent."""

import hashlib
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from core.self_dev.frontier_allowance import FrontierAllowance
from core.subscription_proxy import server


CONSULT = "/v1/frontier/consult"
ORDINARY = "/v1/chat/completions"
PROMPT = "Why might a transaction stall?"


@pytest.fixture(params=["codex", "sonnet"])
def route(request, tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_FRONTIER_ALLOWANCE_DB", str(tmp_path / "ledger"))
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "1")
    monkeypatch.setenv("MAEZ_EGRESS_TELEMETRY_KEY", "fake-key")
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "calls.db")
    monkeypatch.setattr(server, "_BUDGET_LOCKS", {})
    model = request.param
    adapter = server._route(model)
    call = AsyncMock(return_value=server.CallResult(reply="advice", model_used=model))
    monkeypatch.setattr(adapter, "call", call)
    for period in ("HOURLY", "DAILY"):
        monkeypatch.setenv(f"MAEZ_{adapter.name.upper()}_{period}_CAP", "1")
    body = {"model": model, "messages": [{"role": "user", "content": PROMPT}]}
    return TestClient(server.app), adapter.name, body, call


def authorize(provider, *, daily=None):
    allowance = FrontierAllowance()
    allowance.provision(provider, daily=daily)
    digest = hashlib.sha256(PROMPT.encode()).hexdigest()
    row = allowance.reserve(provider, payload_sha256=digest)
    assert allowance.settle(row["request_id"], send=True)
    return {"X-Maez-Caller": "frontier_consult", "X-Maez-Consult-Id": row["request_id"]}


@pytest.mark.parametrize("period", ["HOURLY", "DAILY"])
def test_only_claimed_consult_can_run_after_ordinary_caps(route, monkeypatch, period):
    client, provider, body, call = route
    monkeypatch.setenv(f"MAEZ_{provider.upper()}_{period}_CAP", "0")
    monkeypatch.setenv(f"MAEZ_{provider.upper()}_{'DAILY' if period == 'HOURLY' else 'HOURLY'}_CAP", "5")
    headers = authorize(provider, daily=1)
    assert client.post(ORDINARY, json=body, headers=headers).status_code == 403
    assert client.post(ORDINARY, json=body).status_code == 429
    assert client.post(CONSULT, json=body, headers=headers).status_code == 200
    assert client.post(CONSULT, json=body, headers=headers).status_code == 403
    assert FrontierAllowance().reserve(provider)["reason"] == "daily_cap_exhausted"
    call.assert_awaited_once()


def test_consult_cannot_starve_ordinary_routes_or_exempt_spoofed_calls(route):
    client, provider, body, call = route
    assert client.post(CONSULT, json=body, headers=authorize(provider)).status_code == 200
    budget = client.get("/budget").json()[provider]
    assert budget["hourly_used"] == budget["daily_used"] == 0
    spoof = dict(body, provenance_source="frontier_consult")
    assert client.post(ORDINARY, json=spoof).status_code == 200
    assert client.post(ORDINARY, json=spoof).status_code == 429
    assert call.await_count == 2


def test_provider_throttle_returned_despite_full_proxy_budget(route):
    client, provider, body, call = route
    assert client.post(ORDINARY, json=body).status_code == 200
    call.side_effect = server.CliError("rate_limited")
    response = client.post(CONSULT, json=body, headers=authorize(provider))
    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    assert call.await_count == 2
