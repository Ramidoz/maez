"""Offline standing-consultation accounting. Never touch the owner's ledger."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
import os
import sqlite3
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
    for provider in ("codex", "claude"):
        grant = ledger_at(path).status(provider)
        assert grant["reason"] is None
        assert grant["daily_limit"] is grant["monthly_limit"] is None
    with pytest.raises(ValueError):
        ledger.reserve("unknown")


@pytest.mark.parametrize(("provider", "calls"), [("codex", 601), ("claude", 151)])
def test_default_grants_count_past_previous_caps_and_revoke(tmp_path, provider, calls):
    ledger = ledger_at(tmp_path / "ledger.db", today=lambda: date(2026, 1, 1))
    ledger.provision()
    for _ in range(calls):
        grant = ledger.reserve(provider)
        assert grant["reason"] is None
        assert ledger.settle(grant["request_id"])
    ledger.revoke(provider)
    assert ledger.reserve(provider)["reason"] == "revoked"
    status = ledger.status(provider)
    assert status["daily_used"] == status["monthly_used"] == calls


def test_independent_optional_caps(tmp_path):
    ledger = ledger_at(tmp_path / "ledger.db")
    ledger.provision("codex", daily_cap=1)
    ledger.provision("claude", monthly_cap=1)
    for provider, limit, unbounded in (("codex", "daily", "monthly"), ("claude", "monthly", "daily")):
        grant = ledger.reserve(provider)
        assert grant["reason"] is None
        assert grant[f"{limit}_limit"] == 1
        assert grant[f"{unbounded}_limit"] is None
        assert ledger.reserve(provider)["reason"] == f"{limit}_cap_exhausted"


def test_upgrade_prior_grants_only_on_explicit_provision(tmp_path):
    path = tmp_path / "ledger.db"
    path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db:
        # a9e8fd76 required both caps, even if the owner didn't specify one.
        db.executescript("""
            CREATE TABLE allowance (
                provider TEXT PRIMARY KEY, daily INTEGER NOT NULL CHECK(daily>0),
                monthly INTEGER NOT NULL CHECK(monthly>0), revoked INTEGER NOT NULL) STRICT;
            CREATE TABLE consultations (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, day TEXT NOT NULL,
                dispatched INTEGER NOT NULL DEFAULT 0, payload_sha256 TEXT) STRICT;
            INSERT INTO allowance VALUES ('codex',1,7,0), ('claude',10,150,1);
            INSERT INTO consultations VALUES ('spent','codex','2026-02-01',2,NULL),
                                             ('older','claude','2026-02-01',1,NULL);
        """)
    ledger = ledger_at(path, today=lambda: date(2026, 2, 1))
    assert ledger.reserve("codex")["reason"] == "daily_cap_exhausted"
    assert ledger.reserve("claude")["reason"] == "revoked"
    ledger.provision("claude")
    unchanged = ledger.status("codex")
    assert unchanged["reason"] == "daily_cap_exhausted"
    assert unchanged["daily_limit"] == 1 and unchanged["monthly_limit"] == 7
    assert unchanged["daily_used"] == 1
    updated = ledger.status("claude")
    assert updated["reason"] is None
    assert updated["daily_limit"] is updated["monthly_limit"] is None
    assert updated["monthly_used"] == 1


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
    assert run("provision", "--provider", "claude", "--monthly-cap", "7")["claude"]["daily_limit"] is None
    assert run("status")["claude"]["monthly_limit"] == 7
    limited = run("provision", "--provider", "codex", "--daily-cap", "4")["codex"]
    assert limited["daily_limit"] == 4 and limited["monthly_limit"] is None
    for grant in run("provision").values():
        assert grant["daily_limit"] is grant["monthly_limit"] is None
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
