"""Decision 34. One owner-provisioned allowance for Tavily basic public searches.

UTC calendar periods. A reservation survives process death and counts against
both applicable limits until we can prove that no request left the process.
No queries, results or credentials belong in this store.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import uuid

from core.infra import paths

BASIC_MILLS = 8
MONTHLY_MILLS = 20_000
DAILY_AUTONOMOUS = 50
_owner_turn = ContextVar("owner_public_search", default=False)


@contextmanager
def owner_search_turn():
    """Only the foreground controller sets this. Tool arguments cannot set it."""
    token = _owner_turn.set(True)
    try:
        yield
    finally:
        _owner_turn.reset(token)


def autonomous_search() -> bool:
    return not _owner_turn.get()


def _utc_today():
    return datetime.now(timezone.utc).date()


class TavilyAllowance:
    def __init__(self, path=None, *, today=_utc_today):
        self.path = Path(path) if path else paths.memory_dir() / "plastic" / "tavily.sqlite3"
        self.today = today

    def provision(self):
        """Explicit owner operation. Never create or reset authority on use."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
        with self._transaction() as db:
            db.execute("""CREATE TABLE allowance (
                id INTEGER PRIMARY KEY CHECK(id=1), revoked INTEGER NOT NULL) STRICT""")
            db.execute("INSERT INTO allowance VALUES (1,0)")
            db.execute("""CREATE TABLE searches (
                id TEXT PRIMARY KEY, day TEXT NOT NULL, autonomous INTEGER NOT NULL,
                dispatched INTEGER NOT NULL DEFAULT 0) STRICT""")
            db.execute("CREATE INDEX search_day ON searches(day)")

    @contextmanager
    def _transaction(self, *, readonly=False):
        if self.path.is_symlink() or self.path.stat().st_mode & 0o777 != 0o600:
            raise PermissionError("unsafe search ledger")
        uri = self.path.absolute().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _revoked(db):
        row = db.execute("SELECT revoked FROM allowance WHERE id=1").fetchone()
        if row is None:
            raise sqlite3.DatabaseError("missing search allowance")
        return row[0] != 0

    def revoke(self):
        with self._transaction() as db:
            db.execute("UPDATE allowance SET revoked=1")

    def _read(self, db, day, autonomous):
        used, daily = db.execute("""
            SELECT count(*), count(*) FILTER (WHERE day=? AND autonomous=1)
            FROM searches WHERE day BETWEEN ? AND ?
        """, (day, day[:7] + "-01", day[:7] + "-31")).fetchone()
        reason = None
        if self._revoked(db):
            reason = "allowance_revoked"
        elif (used + 1) * BASIC_MILLS > MONTHLY_MILLS:
            reason = "monthly_budget_exhausted"
        elif autonomous and daily >= DAILY_AUTONOMOUS:
            reason = "daily_budget_exhausted"
        return dict(reason=reason, provider="tavily", monthly_used=used,
                    monthly_limit=MONTHLY_MILLS // BASIC_MILLS, basic_mills=BASIC_MILLS,
                    daily_autonomous_used=daily, daily_autonomous_limit=DAILY_AUTONOMOUS)

    def status(self, *, autonomous):
        with self._transaction(readonly=True) as db:
            return self._read(db, self.today().isoformat(), autonomous)

    def reserve(self, *, autonomous, request_id=None):
        with self._transaction() as db:
            day = self.today().isoformat()
            budget = self._read(db, day, autonomous)
            if not budget["reason"]:
                db.execute("INSERT INTO searches(id,day,autonomous) VALUES (?,?,?)",
                           (request_id or uuid.uuid4().hex, day, int(autonomous)))
                budget["monthly_used"] += 1
                budget["daily_autonomous_used"] += int(autonomous)
            return budget

    def release_failed_connect(self, request_id, *, autonomous):
        """The fixed-host opener proved the connection never reached HTTP."""
        with self._transaction() as db:
            db.execute("DELETE FROM searches WHERE id=? AND dispatched=1", (request_id,))
            return self._read(db, self.today().isoformat(), autonomous)

    def settle(self, request_id, *, send):
        """Final revocation/period check after DNS. Never refund a dispatched call."""
        with self._transaction() as db:
            day = self.today().isoformat()
            if send and not self._revoked(db):
                if db.execute("""UPDATE searches SET dispatched=1
                                WHERE id=? AND day=? AND dispatched=0""", (request_id, day)).rowcount:
                    return True
            db.execute("DELETE FROM searches WHERE id=? AND dispatched=0", (request_id,))
            return False


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["provision", "revoke"])
    ledger = TavilyAllowance()
    if parser.parse_args().operation == "provision":
        ledger.provision()
    else:
        ledger.revoke()
