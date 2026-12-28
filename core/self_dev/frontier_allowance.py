"""Owner-provisioned UTC consultation caps for consult_frontier (Decision 34).

Separate from D1's one-shot source grants. As in search.tavily_allowance,
reservations count even after a crash. Only the transport may attest to a
failed connection. Store no prompts, replies or credentials.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid

from core.infra import paths

DEFAULT_CAPS = {"codex": (40, 600), "claude": (10, 150)}


def _utc_today():
    return datetime.now(timezone.utc).date()


def _providers(provider):
    if provider is None:
        return tuple(DEFAULT_CAPS)
    if provider not in DEFAULT_CAPS:
        raise ValueError("expected codex or claude")
    return (provider,)


class FrontierAllowance:
    def __init__(self, path=None, *, today=_utc_today):
        target = path or os.environ.get("MAEZ_FRONTIER_ALLOWANCE_DB")
        self.path = Path(target) if target else paths.memory_dir() / "plastic" / "frontier_allowance.sqlite3"
        self.today = today

    @contextmanager
    def _transaction(self, *, readonly=False):
        info = self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid()):
            raise PermissionError("unsafe frontier ledger")
        uri = self.path.absolute().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            yield db

    def provision(self, provider=None, *, daily=None, monthly=None):
        """Explicitly replace a grant without resetting consumption."""
        providers = _providers(provider)
        for cap in (daily, monthly):
            if cap is not None and (type(cap) is not int or cap <= 0):
                raise ValueError("caps must be positive integers")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
        except FileExistsError:
            pass
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS allowance (
                provider TEXT PRIMARY KEY, daily INTEGER NOT NULL CHECK(daily>0),
                monthly INTEGER NOT NULL CHECK(monthly>0), revoked INTEGER NOT NULL) STRICT""")
            db.execute("""CREATE TABLE IF NOT EXISTS consultations (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, day TEXT NOT NULL,
                dispatched INTEGER NOT NULL DEFAULT 0, payload_sha256 TEXT) STRICT""")
            db.execute("CREATE INDEX IF NOT EXISTS usage ON consultations(provider,day)")
            for name in providers:
                default_day, default_month = DEFAULT_CAPS[name]
                db.execute("INSERT OR REPLACE INTO allowance VALUES (?,?,?,0)",
                           (name, daily or default_day, monthly or default_month))
                self._invalidate(db, name)

    @staticmethod
    def _invalidate(db, provider):
        """Cancel local reservations and retire proxy claims without erasing spend."""
        db.execute("DELETE FROM consultations WHERE provider=? AND dispatched=0", (provider,))
        db.execute("UPDATE consultations SET payload_sha256=NULL WHERE provider=? AND dispatched=1",
                   (provider,))

    def revoke(self, provider=None):
        with suppress(FileNotFoundError), self._transaction() as db:
            for name in _providers(provider):
                db.execute("UPDATE allowance SET revoked=1 WHERE provider=?", (name,))
                self._invalidate(db, name)

    def _budget(self, provider, *, reserve=False, request_id=None, payload_sha256=None):
        if provider not in DEFAULT_CAPS:
            raise ValueError("expected codex or claude")
        absent = dict(provider=provider, reason="unprovisioned")
        try:
            with self._transaction(readonly=not reserve) as db:
                row = db.execute("SELECT daily, monthly, revoked FROM allowance WHERE provider=?",
                                 (provider,)).fetchone()
                if row is None:
                    return absent
                daily, monthly, revoked = row
                day = self.today().isoformat()
                used, today = db.execute("""
                    SELECT count(*), count(*) FILTER (WHERE day=?)
                    FROM consultations WHERE provider=? AND day BETWEEN ? AND ?
                """, (day, provider, day[:7] + "-01", day[:7] + "-31")).fetchone()
                reason = None
                if revoked:
                    reason = "revoked"
                elif used >= monthly:
                    reason = "monthly_cap_exhausted"
                elif today >= daily:
                    reason = "daily_cap_exhausted"
                result = dict(provider=provider, reason=reason, daily_limit=daily,
                              monthly_limit=monthly, daily_used=today, monthly_used=used)
                if reserve and not reason:
                    result["request_id"] = request_id or uuid.uuid4().hex
                    db.execute("INSERT INTO consultations(id,provider,day,payload_sha256) VALUES (?,?,?,?)",
                               (result["request_id"], provider, day, payload_sha256))
                    result["daily_used"] += 1
                    result["monthly_used"] += 1
                return result
        except FileNotFoundError:
            return absent

    def status(self, provider):
        return self._budget(provider)

    def reserve(self, provider, *, request_id=None, payload_sha256=None):
        if payload_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", payload_sha256):
            raise ValueError("expected a SHA-256 hex digest")
        return self._budget(provider, reserve=True, request_id=request_id, payload_sha256=payload_sha256)

    def settle(self, request_id, *, send=True):
        """Claim once immediately before transmission, or cancel while unsent."""
        with self._transaction() as db:
            if send and db.execute("""
                UPDATE consultations SET dispatched=1 WHERE id=? AND day=? AND dispatched=0
                AND provider IN (SELECT provider FROM allowance WHERE revoked=0)
            """, (request_id, self.today().isoformat())).rowcount:
                return True
            db.execute("DELETE FROM consultations WHERE id=? AND dispatched=0", (request_id,))
            return False

    def claim_dispatch(self, provider, request_id, payload_sha256):
        """Proxy only. Consume one settled dispatch for this exact body and grant."""
        if (not isinstance(provider, str) or provider not in DEFAULT_CAPS
                or not isinstance(request_id, str) or not isinstance(payload_sha256, str)):
            return False
        with suppress(FileNotFoundError), self._transaction() as db:
            return bool(db.execute("""
                UPDATE consultations SET dispatched=2, payload_sha256=NULL
                WHERE provider=? AND id=? AND payload_sha256=? AND day=? AND dispatched=1
                AND provider IN (SELECT provider FROM allowance WHERE revoked=0)
            """, (provider, request_id, payload_sha256, self.today().isoformat())).rowcount)
        return False

    def release_failed_connect(self, request_id):
        """Only for proven pre-HTTP connection refusal. Never refund timeouts."""
        with self._transaction() as db:
            db.execute("DELETE FROM consultations WHERE id=? AND dispatched=1", (request_id,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("provision", "status", "revoke"))
    parser.add_argument("--provider", choices=(*DEFAULT_CAPS, "both"), default="both")
    parser.add_argument("--daily", type=int)
    parser.add_argument("--monthly", type=int)
    args = parser.parse_args()
    provider = None if args.provider == "both" else args.provider
    ledger = FrontierAllowance()
    if args.operation != "provision" and (args.daily is not None or args.monthly is not None):
        parser.error("only provision accepts caps")
    if args.operation == "provision":
        ledger.provision(provider, daily=args.daily, monthly=args.monthly)
    elif args.operation == "revoke":
        ledger.revoke(provider)
    print(json.dumps({name: ledger.status(name) for name in _providers(provider)}))


if __name__ == "__main__":
    main()
