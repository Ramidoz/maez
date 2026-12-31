"""Quarantined Jetson observations (Decisions 24, 27, 29 and 32).

Only intake can create or mutate this database. Reads are scoped to the
currently provisioned key and never participate in lifecycle accounting.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import time

from core.body.jetson_physiology import (
    INNOVATION_SCHEMA_VERSION,
    effective_report_freshness,
    jetson_innovation_shadow_enabled,
    jetson_physiology_shadow_enabled,
    number,
    parse_report,
    valid_transition,
    verify_innovation_envelope,
    verify_report,
)
from core.infra.paths import memory_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS high_water(key_id TEXT PRIMARY KEY, last_seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS latest(key_id TEXT PRIMARY KEY, received_at REAL NOT NULL,
                                  report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transitions(key_id TEXT NOT NULL, event_seq INTEGER NOT NULL,
    outage_end REAL, event TEXT NOT NULL, PRIMARY KEY(key_id, event_seq));
"""
# The latest append per key is its replay cursor. Retain every observed boot
# so a delayed delivery from a retired boot can never reopen that sequence.
_INNOVATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS jetson_innovation_cues(
    id INTEGER PRIMARY KEY, key_id TEXT NOT NULL, received_at REAL NOT NULL,
    boot_id TEXT NOT NULL, seq INTEGER NOT NULL, previous_boot_id TEXT,
    provenance TEXT NOT NULL CHECK(provenance='SENSED'),
    live_influence INTEGER NOT NULL DEFAULT 0 CHECK(live_influence=0),
    envelope TEXT NOT NULL, UNIQUE(key_id, boot_id, seq)
);
CREATE INDEX IF NOT EXISTS jetson_cues_recent ON jetson_innovation_cues(key_id, id);
CREATE TRIGGER IF NOT EXISTS jetson_cues_no_replace BEFORE INSERT ON jetson_innovation_cues
    WHEN EXISTS (SELECT 1 FROM jetson_innovation_cues WHERE id=NEW.id)
      OR EXISTS (SELECT 1 FROM jetson_innovation_cues
                 WHERE key_id=NEW.key_id AND boot_id=NEW.boot_id AND seq=NEW.seq)
    BEGIN SELECT RAISE(ABORT, 'append-only Jetson cues'); END;
CREATE TRIGGER IF NOT EXISTS jetson_cues_no_update BEFORE UPDATE ON jetson_innovation_cues
    BEGIN SELECT RAISE(ABORT, 'append-only Jetson cues'); END;
CREATE TRIGGER IF NOT EXISTS jetson_cues_no_delete BEFORE DELETE ON jetson_innovation_cues
    BEGIN SELECT RAISE(ABORT, 'append-only Jetson cues'); END;
"""
_TAG = "[EXTERNAL JETSON WITNESS — quarantined limb observation, not lived memory]"


@dataclass(frozen=True)
class Intake:
    status: str
    seq: int | None = None


def _credentials():
    path = os.environ.get("MAEZ_JETSON_PHYSIOLOGY_KEY_FILE")
    if not path:
        raise ValueError("missing key")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("unsafe key")
        key = stream.read()
    if len(key) < 32:
        raise ValueError("short key")
    return key, hashlib.sha256(key).hexdigest()[:16]


def _innovation_enabled():
    # The existing loopback route requires physiology intake too.
    return jetson_physiology_shadow_enabled() and jetson_innovation_shadow_enabled()


class JetsonPhysiologyStore:
    def __init__(self, db_path=None):
        self.path = (
            Path(db_path) if db_path is not None else memory_dir() / "jetson_physiology_witness.db"
        )

    def ingest(self, payload, *, received_at) -> Intake:
        if not jetson_physiology_shadow_enabled():
            return Intake("disabled")
        if (
            type(payload) is dict
            and payload.get("schema_version") == INNOVATION_SCHEMA_VERSION
            and jetson_innovation_shadow_enabled()
        ):
            return self.ingest_innovation_cue(payload, received_at=received_at)
        if not number(received_at) or received_at < 0:
            return Intake("invalid")
        try:
            key, kid = _credentials()
        except (OSError, ValueError):
            return Intake("misconfigured")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT last_seq FROM high_water WHERE key_id=?", (kid,)).fetchone()
            status, report = verify_report(payload, key, last_seq=row[0] if row else 0)
            if report is None:
                return Intake(status)
            db.execute("INSERT OR REPLACE INTO high_water VALUES(?,?)", (kid, report.seq))
            db.execute(
                "INSERT OR REPLACE INTO latest VALUES(?,?,?)",
                (kid, received_at, json.dumps(payload)),
            )
            # Retransmitted history cannot rewrite a previously recorded event.
            db.executemany(
                "INSERT OR IGNORE INTO transitions VALUES(?,?,?,?)",
                [
                    (kid, e["seq"], e["outage_end"], json.dumps(e))
                    for e in report.recent_transitions
                ],
            )
            db.execute(
                "DELETE FROM transitions WHERE key_id=? AND event_seq IN "
                "(SELECT event_seq FROM transitions WHERE key_id=? "
                "ORDER BY event_seq DESC LIMIT -1 OFFSET 256)",
                (kid, kid),
            )
            return Intake(status, report.seq)

    def ingest_innovation_cue(self, payload, *, received_at) -> Intake:
        """Authenticate before opening storage. Never advance the v1 witness."""
        if not _innovation_enabled():
            return Intake("disabled")
        if type(payload) is not dict or not number(received_at) or received_at < 0:
            return Intake("invalid")
        # Verify exactly the snapshot we append, including both nested maps.
        # A caller can still hold the original while SQLite waits for a writer.
        try:
            raw = json.dumps(payload, allow_nan=False, sort_keys=True, separators=(",", ":"))
            snapshot = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return Intake("invalid")
        try:
            key, kid = _credentials()
            status, cue = verify_innovation_envelope(snapshot, key)
        except (OSError, ValueError, ImportError):
            return Intake("misconfigured")
        if cue is None:
            return Intake(status)
        boot, seq = cue["boot_id"], cue["seq"]
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The HTTP route lock is shared with heartbeats. Give up on a busy
        # shadow write well inside one sensor tick (the route returns 503).
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.executescript(_INNOVATION_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            last = db.execute(
                "SELECT boot_id, seq FROM jetson_innovation_cues "
                "WHERE key_id=? ORDER BY id DESC LIMIT 1",
                (kid,),
            ).fetchone()
            previous_boot = None
            if last and last[0] == boot:
                if seq <= last[1]:
                    return Intake("replay")
            elif last:
                if db.execute(
                    "SELECT 1 FROM jetson_innovation_cues WHERE key_id=? AND boot_id=? LIMIT 1",
                    (kid, boot),
                ).fetchone():
                    return Intake("replay")
                previous_boot = last[0]
            db.execute(
                "INSERT INTO jetson_innovation_cues "
                "(key_id, received_at, boot_id, seq, previous_boot_id, provenance, envelope) "
                "VALUES(?,?,?,?,?,?,?)",
                (kid, received_at, boot, seq, previous_boot, cue["provenance"], raw),
            )
            return Intake("accepted", seq)

    def recent_innovation_cues(self, limit=20) -> list[dict]:
        """Newest arrivals first, reverified under the active key. Never create a DB."""
        if not _innovation_enabled() or type(limit) is not int or limit <= 0:
            return []
        try:
            key, kid = _credentials()
            uri = self.path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
                rows = db.execute(
                    "SELECT boot_id, seq, previous_boot_id, received_at, live_influence, envelope "
                    "FROM jetson_innovation_cues WHERE key_id=? ORDER BY id DESC LIMIT ?",
                    (kid, min(limit, 100)),
                ).fetchall()
            result = []
            for boot, seq, previous, received, influence, raw in rows:
                _, cue = verify_innovation_envelope(json.loads(raw), key)
                if not cue or (cue["boot_id"], cue["seq"]) != (boot, seq) or influence != 0:
                    return []
                result.append(
                    dict(
                        cue,
                        received_at=received,
                        previous_boot_id=previous,
                        live_influence=influence,
                    )
                )
            return result
        except (OSError, ValueError, ImportError, sqlite3.Error, RecursionError):
            return []

    def innovation_status(self) -> dict:
        """Shadow-only receipt. BOOTTIME conveys no host-clock freshness."""
        enabled = _innovation_enabled()
        rows = self.recent_innovation_cues(limit=1) if enabled else []
        last = rows[0] if rows else {}
        return dict(
            enabled=enabled,
            state="available" if rows else ("unavailable" if enabled else "disabled"),
            boot_id=last.get("boot_id"),
            last_seq=last.get("seq"),
            received_at=last.get("received_at"),
        )

    def _read(self, outage_window):
        key, kid = _credentials()
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
            db.execute("BEGIN")
            latest = db.execute(
                "SELECT received_at, report, last_seq FROM latest JOIN high_water USING(key_id) "
                "WHERE key_id=?",
                (kid,),
            ).fetchone()
            if not latest:
                return None
            received, raw, seq = latest
            report = parse_report(json.loads(raw), key, last_seq=0)
            if report is None or report.seq != seq:
                return None
            count = db.execute(
                "SELECT count(*) FROM transitions WHERE key_id=?", (kid,)
            ).fetchone()[0]
            # Filter before choosing the last event. Jetson's wall clock can step.
            row = db.execute(
                "SELECT event FROM transitions WHERE key_id=? AND outage_end BETWEEN ? AND ? "
                "ORDER BY event_seq DESC LIMIT 1",
                (kid, *outage_window),
            ).fetchone()
            outage = json.loads(row[0]) if row else None
            if outage and not valid_transition(outage):
                return None
            return report, received, count, outage

    def health_snapshot(self, *, now=None) -> dict:
        return self._snapshot(now, (0, math.inf))

    def _snapshot(self, now, outage_window):
        enabled = jetson_physiology_shadow_enabled()
        empty = dict(
            enabled=enabled,
            state="unavailable" if enabled else "disabled",
            last_seq=None,
            age_seconds=None,
            stale_after_s=None,
            jetson_boot_id=None,
            jetson_uptime_s=None,
            jetson_power_mw=None,
            jetson_cpu_c=None,
            witness_state="unknown",
            verified_transition_count=0,
            latest_outage=None,
        )
        if not enabled:
            return empty
        try:
            result = self._read(outage_window)
        except (OSError, ValueError, sqlite3.Error, RecursionError):
            return empty
        if not result:
            return empty
        report, received, count, outage = result
        now = time.time() if now is None else now
        state = effective_report_freshness(report, received_at=received, now=now)
        if state == "unknown":
            return empty
        witness_state = "unknown"
        if report.witness:
            seen = report.witness["observed_at"]
            # The latest probe may postdate the tick. Never use a new delivery
            # to refresh an old probe or infer freshness across a clock reversal.
            if seen <= received:
                witness_state = (
                    "stale" if now - seen > report.stale_after_s else report.witness["state"]
                )
        return dict(
            enabled=True,
            state=state,
            last_seq=report.seq,
            age_seconds=now - received,
            stale_after_s=report.stale_after_s,
            jetson_boot_id=report.boot_id,
            jetson_uptime_s=report.uptime_s,
            jetson_power_mw=report.physiology["VDD_IN_mw"],
            jetson_cpu_c=report.physiology["cpu_c"],
            witness_state=witness_state,
            verified_transition_count=count,
            latest_outage=outage,
        )

    def external_witness(self, *, now=None, window_hours=24.0) -> tuple[str, dict]:
        """One snapshot for both the text and its receipt."""
        now = time.time() if now is None else now
        snap = self._snapshot(now, (now - window_hours * 3600, now))
        if snap["last_seq"] is None:
            return "", {}
        lines = [
            _TAG,
            f"{snap['state']} — last verified report {snap['age_seconds']:.1f} s ago "
            f"(learned horizon {snap['stale_after_s']:g} s)",
        ]
        if snap["state"] == "fresh":
            vitals = [f"Jetson uptime {snap['jetson_uptime_s']:g} s"]
            if snap["jetson_power_mw"] is not None:
                vitals.append(f"input {snap['jetson_power_mw'] / 1000:g} W")
            if snap["jetson_cpu_c"] is not None:
                vitals.append(f"CPU {snap['jetson_cpu_c']:g} °C")
            lines.append(", ".join(vitals))
        event = snap["latest_outage"]
        if event:
            lines.extend(_outage_lines(event))
        return "\n".join(lines), snap

    def describe_external_witness(self, *, now=None, window_hours=24.0) -> str:
        return self.external_witness(now=now, window_hours=window_hours)[0]


def _outage_lines(event):
    from core.time.temporal_spine import owner_timezone

    zone = owner_timezone()

    def stamp(value):
        try:
            utc = datetime.fromtimestamp(value, timezone.utc)
            return f"{utc.isoformat()} ({utc.astimezone(zone).isoformat()} local)"
        except (OverflowError, OSError, ValueError):
            return f"{value} UTC epoch seconds"

    span = event["observed_seconds"]
    duration = "duration unknown" if span is None else f"~{math.ceil(span)} s (rounded up)"
    if event["crossed_session"]:
        duration += ", bounded across Jetson sampler sessions"
    change = "changed" if event["boot_changed"] else "change not observed"
    return [
        f"Jetson first missed alive probe → first alive reply: "
        f"{stamp(event['outage_start'])} → {stamp(event['outage_end'])}",
        f"Observed endpoint span {duration}. Aurora daemon boot_time {change}.",
    ]


def describe_external_witness(*, now=None, window_hours=24.0) -> str:
    return JetsonPhysiologyStore().describe_external_witness(now=now, window_hours=window_hours)
