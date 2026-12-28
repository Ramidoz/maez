"""Offline standing-consultation accounting. Never touch the owner's ledger."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import os
import subprocess
import sys

import pytest


def ledger_at(path, **kwargs):
    from core.self_dev.frontier_allowance import FrontierAllowance
    return FrontierAllowance(path, **kwargs)


def test_missing_and_partial_grants_are_closed(tmp_path):
    path = tmp_path / "plastic" / "frontier.sqlite3"
    ledger = ledger_at(path)
    assert ledger.reserve("codex")["reason"] == "unprovisioned"
    assert not path.exists()
    ledger.provision("claude")
    assert path.stat().st_mode & 0o777 == 0o600
    assert ledger.reserve("codex")["reason"] == "unprovisioned"
    ledger.provision("codex")
    for provider, limits in (("codex", (40, 600)), ("claude", (10, 150))):
        grant = ledger_at(path).status(provider)
        assert grant["reason"] is None
        assert (grant["daily_limit"], grant["monthly_limit"]) == limits
    with pytest.raises(ValueError):
        ledger.reserve("unknown")


def test_atomic_limits_and_utc_rollover(tmp_path):
    path = tmp_path / "ledger.db"
    day = date(2026, 1, 30)

    def fresh():
        return ledger_at(path, today=lambda: day)

    ledger = fresh()
    ledger.provision("codex", daily=3, monthly=4)
    ledger.provision("claude", daily=1)
    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(lambda _: fresh().reserve("codex")["reason"], range(24)))
        assert results.count(None) == 3
        assert results.count("daily_cap_exhausted") == 21
        assert not ledger.reserve("claude")["reason"]
        assert ledger.reserve("claude")["reason"] == "daily_cap_exhausted"
        day = date(2026, 1, 31)
        results = list(pool.map(lambda _: fresh().reserve("codex")["reason"], range(8)))
        assert results.count(None) == 1
        assert results.count("monthly_cap_exhausted") == 7
    assert ledger.status("codex")["monthly_used"] == 4
    day = date(2026, 2, 1)
    assert not ledger.reserve("codex")["reason"]
    assert ledger.status("codex")["monthly_used"] == 1


def test_revoke_cancels_pending_and_preserves_spend(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    ledger.provision()
    assert ledger.settle(ledger.reserve("codex")["request_id"], send=True)
    pending = ledger.reserve("codex")["request_id"]
    ledger.revoke("codex")
    assert ledger.reserve("codex")["reason"] == "revoked"
    assert ledger.status("claude")["reason"] is None
    ledger.provision("codex", daily=1)
    assert not ledger.settle(pending, send=True)
    assert ledger.status("codex")["daily_used"] == 1
    assert ledger.reserve("codex")["reason"] == "daily_cap_exhausted"
    ledger.revoke()
    assert ledger.status("claude")["reason"] == ledger.status("codex")["reason"] == "revoked"


def test_settle_once_and_only_refund_known_pre_send(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    ledger.provision()
    assert not ledger.settle(ledger.reserve("codex")["request_id"], send=False)
    assert ledger.status("codex")["daily_used"] == 0
    ledger.reserve("codex", request_id="timeout")
    assert ledger.settle("timeout", send=True)
    assert not ledger.settle("timeout", send=True)
    assert not ledger.settle("timeout", send=False)
    assert ledger.status("codex")["daily_used"] == 1
    ledger.reserve("codex", request_id="refused")
    assert ledger.settle("refused", send=True)
    ledger.release_failed_connect("refused")
    assert ledger.status("codex")["daily_used"] == 1


def test_owner_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_FRONTIER_ALLOWANCE_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))

    def run(*args):
        command = [sys.executable, "-B", "-m", "core.self_dev.frontier_allowance", *args]
        return json.loads(subprocess.check_output(command, text=True))

    assert run("status")["claude"]["reason"] == "unprovisioned"
    assert run("revoke")["codex"]["reason"] == "unprovisioned"
    run("provision", "--provider", "codex", "--daily", "5", "--monthly", "10")
    assert run("status")["claude"]["reason"] == "unprovisioned"
    assert run("status")["codex"]["daily_limit"] == 5
    run("revoke")
    assert run("status")["codex"]["reason"] == "revoked"


def test_unsafe_ledger_never_spends(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = ledger_at(path)
    ledger.provision()
    link = tmp_path / "other.db"
    link.symlink_to(path)
    with pytest.raises(PermissionError):
        ledger_at(link).reserve("claude")
    os.chmod(path, 0o644)
    with pytest.raises(PermissionError):
        ledger.reserve("codex")


@pytest.mark.parametrize("cap", [0, -1, 2.5, True])
def test_invalid_provision_never_activates(cap, tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    with pytest.raises(ValueError):
        ledger.provision(daily=cap)
    assert ledger.status("codex")["reason"] == "unprovisioned"


def test_pending_lookup_is_bound_to_day_and_grant(tmp_path):
    day = date(2026, 1, 31)
    ledger = ledger_at(tmp_path / "ledger.db", today=lambda: day)
    ledger.provision()
    pending = ledger.reserve("claude")["request_id"]
    day = date(2026, 2, 1)
    assert not ledger.settle(pending, send=True)
    pending = ledger.reserve("claude")["request_id"]
    ledger.revoke("claude")
    assert not ledger.settle(pending, send=True)
    assert ledger.status("claude")["monthly_used"] == 0


def test_proxy_claim_bound_to_exact_dispatch_once(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    ledger.provision(daily=1)
    digest = "a" * 64
    rid = ledger.reserve("codex", payload_sha256=digest)["request_id"]
    assert not ledger.claim_dispatch("codex", rid, digest)
    assert ledger.settle(rid)
    assert not ledger.claim_dispatch("claude", rid, digest)
    assert not ledger.claim_dispatch("codex", rid, "b" * 64)
    assert not ledger.claim_dispatch("codex", "other", digest)
    with ThreadPoolExecutor(8) as pool:
        claims = list(pool.map(lambda _: ledger.claim_dispatch("codex", rid, digest), range(12)))
    assert claims.count(True) == 1
    ledger.release_failed_connect(rid)
    assert ledger.status("codex")["daily_used"] == 1
    ledger.revoke()
    ledger.provision()
    assert not ledger.claim_dispatch("codex", rid, digest)


@pytest.mark.parametrize("change", ["reprovision", "revoke", "day", "no_digest"])
def test_proxy_claim_rejects_stale_and_unbound_dispatch(tmp_path, change):
    day = date(2026, 1, 30)
    ledger = ledger_at(tmp_path / "ledger.db", today=lambda: day)
    ledger.provision()
    digest = "a" * 64
    rid = ledger.reserve("codex", payload_sha256=None if change == "no_digest" else digest)["request_id"]
    assert ledger.settle(rid)
    if change == "day":
        day = date(2026, 1, 31)
    elif change == "revoke":
        ledger.revoke("codex")
        assert not ledger.claim_dispatch("codex", rid, digest)
        ledger.provision("codex")
    elif change == "reprovision":
        ledger.provision("codex")
    assert not ledger.claim_dispatch("codex", rid, digest)
    assert ledger.status("codex")["monthly_used"] == 1


def test_proxy_claim_denies_missing_grant_and_invalid_digest(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    assert not ledger.claim_dispatch("codex", "unknown", "a" * 64)
    ledger.provision()
    with pytest.raises(ValueError):
        ledger.reserve("codex", payload_sha256="not a digest")
    assert ledger.status("codex")["daily_used"] == 0
