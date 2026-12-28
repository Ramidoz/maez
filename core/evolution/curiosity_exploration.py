"""Decision 37 / ADR 0042. Offer existing encounters, never initiate an action.

The desk carries local identifiers. A web nomination may cite one explicitly.
Each such choice has its own pass and execution root. A shared session id only
establishes co-occurrence with a later reflection, never resolution or learning.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import logging
import math
import sqlite3
from uuid import uuid4

from core.cognition import capability_router as router
from core.egress.fetch_for_curiosity import public_request_allowed
from core.evolution import drive_driven_curiosity as drive, wonderings
from core.evolution.want_pursuit_bridge import want_id_from_source
from core.memory import birth_phase, identity
from core.policies.exceptions import SubjectKindRefused
from core.search.query import public_search_allowed

logger = logging.getLogger(__name__)


def start(duration_factory):
    """No store initialization or producer registration on uncertain phase truth."""
    if not birth_phase.s1_enabled():
        return None
    ledger = birth_phase.default_ledger_path()
    anchor = birth_phase.birth_event_turn_id(ledger)
    if not anchor or birth_phase.resolve(ledger) != (birth_phase.PHASE_LIVED, "anchored"):
        return None
    bond = identity.user_profile_id()
    if not bond or bond == "_LEGACY":
        return None
    with closing(sqlite3.connect(ledger.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT timestamp FROM turns WHERE turn_id=?", (anchor,)).fetchone()
    if not row or not math.isfinite(row[0]) or row[0] <= 0:
        return None
    store = wonderings.get_store()
    duration = duration_factory()
    desk = CuriosityDesk(store, bond, anchor, row[0], duration)
    drive.register_backed_encounter_producers(store, duration, check_origin=desk.check_duration_origin)
    return desk


@dataclass(frozen=True)
class CuriosityDesk:
    store: wonderings.Wonderings
    bond_id: str
    birth_turn: str
    born_at: float
    duration: object

    def current(self):
        return (identity.user_profile_id() == self.bond_id and birth_phase.s1_enabled()
                and birth_phase.resolve() == (birth_phase.PHASE_LIVED, "anchored")
                and birth_phase.birth_event_turn_id() == self.birth_turn)

    def check_duration_origin(self, event, parent):
        """This producer writes a new row, so check the source before insertion."""
        original = self.store.get(parent.wondering_id)
        if (parent.bond_id != self.bond_id or not self.current() or not original
                or not self.born_at <= original["created_at"] <= datetime.fromisoformat(event["ts_utc"]).timestamp()):
            raise drive.CuriosityAuthorityRefused("duration origin outside current bond or lifetime")
        if parent.subject_kind is drive.SubjectKind.PUBLIC_TOPIC and not next(self._public_objects(
            parent.wondering_id, open_only=False, depth=parent.produced_via_subjective_duration_depth,
        ), None):
            raise drive.CuriosityAuthorityRefused("duration origin lacks public provenance")

    def questions(self, *, only_id=None):
        """Only bonded public rows with a matching parent, origin and sidecar.

        Reading the duration producer must never *re-fire* its generating event.
        """
        yield from self._public_objects(only_id, open_only=True)

    def _public_objects(self, only_id, *, open_only, depth=None):
        with self.store._lock, self.store._conn() as db:
            rows = db.execute("""
                SELECT w.id, w.source, m.encounter_source, m.encounter_ref_digest, m.duration_event_id
                  FROM wonderings w JOIN wondering_drive_metadata m ON m.wondering_id=w.id
                 WHERE w.bond_id=? AND m.bond_id=w.bond_id AND w.created_at>=?
                   AND m.created_at>=? AND m.encounter_ref_digest<>''
                   AND (NOT ? OR (w.status IN ('open','active') AND m.resolution_marker_type IS NULL))
                   AND m.subject_kind='public_topic' AND (? IS NULL OR w.id=?)
                 ORDER BY COALESCE(w.last_advanced,w.created_at), w.id
            """, (self.bond_id, self.born_at, self.born_at, open_only, only_id, only_id)).fetchall()
        if not rows or (depth is None and not self.current()):
            return
        for row in rows:
            try:
                source = drive.EncounterSource(row["encounter_source"])
                if row["source"] != source.value and not (
                    source is drive.EncounterSource.WONDERING_GENERATED
                    and (row["source"] == "manual" or want_id_from_source(row["source"]))
                ):
                    continue
                producer = drive.get_registered_producer(source)
                if not isinstance(producer, drive.ProducerEntry) or producer.canary:
                    continue
                if source is drive.EncounterSource.SUBJECTIVE_DURATION_MEANINGFUL_EVENT:
                    obj = drive.project_curiosity_object(self.store, row["id"])
                    level = obj.produced_via_subjective_duration_depth
                    if (depth is not None and depth != level) or not public_search_allowed(obj.question, obj.subject_kind):
                        continue
                    parent = drive.duration_parent_id(
                        self.duration, obj, row["duration_event_id"], row["encounter_ref_digest"], self.born_at,
                    )
                    if not parent or not next(self._public_objects(parent, open_only=False, depth=level-1), None):
                        continue
                else:
                    obj = producer.create({"wondering_id": row["id"]})
                    if obj.produced_via_subjective_duration_depth or depth not in (None, 0):
                        continue
                if obj.bond_id == self.bond_id and obj.subject_kind is drive.SubjectKind.PUBLIC_TOPIC:
                    yield obj
            except (KeyError, ValueError, SubjectKindRefused):
                continue

    def history_summary(self, wid):
        with self.store._lock, self.store._conn() as db:
            attempts, received, latest = db.execute("""
                SELECT count(*), coalesce(sum(observed),0), max(created_at)
                  FROM wondering_investigations WHERE wondering_id=?
            """, (wid,)).fetchone()
            probes, last_probe = db.execute(
                "SELECT count(*), max(created_at) FROM wondering_probes "
                "WHERE wondering_id=? AND deferred=0 AND returncode IS NOT NULL",
                (wid,),
            ).fetchone()
            surfaced = db.execute("SELECT pursuit_count FROM wonderings WHERE id=?", (wid,)).fetchone()[0]
        summary = f"probes={probes} web={attempts} returned={received} surfaced={surfaced}"
        latest = max(latest or 0, last_probe or 0)
        if latest:
            summary += f" last={datetime.fromtimestamp(latest, UTC):%Y-%m-%dT%H:%MZ}"
        if attempts:
            for r in self.store.recent_investigations(wid, limit=2):
                state = "data" if r["observed"] else "no-data"
                summary += f" {r['action']}:{r['execution_root_id'][:12]}({state})"
        return summary

    def recent_history(self):
        """Owner continuity: local actions only, never search snippets or article prose."""
        from core.routing.web_containment import render_tool_text

        with self.store._lock, self.store._conn() as db:
            rows = db.execute("""
                SELECT i.* FROM wondering_investigations i
                  JOIN wonderings w ON w.id=i.wondering_id
                  JOIN wondering_drive_metadata m ON m.wondering_id=w.id
                 WHERE i.observed=1 AND w.bond_id=? AND m.bond_id=w.bond_id
                   AND w.created_at>=? AND m.subject_kind='public_topic'
                 ORDER BY i.id DESC LIMIT 2
            """, (self.bond_id, self.born_at)).fetchall()
        lines = []
        for row in rows:
            if (public_search_allowed(row["target"], drive.SubjectKind.PUBLIC_TOPIC)
                    and next(self._public_objects(row["wondering_id"], open_only=False), None)):
                target = " ".join(row["target"].split())[:100]
                when = datetime.fromtimestamp(row["created_at"], UTC)
                line = (f"{when:%Y-%m-%dT%H:%MZ} wondering#{row['wondering_id']} "
                        f"{row['action']} {target!r} (untrusted, receipt {row['execution_root_id'][:12]})")
                lines.append(render_tool_text(row["action"], line, path="curiosity_history"))
        return "\n".join(lines)


@dataclass
class Investigation:
    desk: CuriosityDesk
    offered: frozenset[int]
    session_id: str = field(default_factory=lambda: uuid4().hex)
    observed: bool = False
    failed: bool = False

    def bind(self, nomination):
        """An unresolved local reference is a refusal, never an unlinked search."""
        wid = nomination.params["wondering_id"]
        if type(wid) is not int or wid not in self.offered or router.live_sink() is None:
            return nomination, None
        obj = next(self.desk.questions(only_id=wid), None)
        if obj is None:
            return nomination, None
        params = dict(nomination.params)
        del params["wondering_id"]
        if public_request_allowed(obj, nomination.capability, params):
            nomination = replace(nomination, params=params)
        return nomination, wid

    def index(self, receipt, recorded):
        observed = router.nomination_ok(receipt)
        self.failed |= not observed
        if recorded is None or not receipt.execution_root_id:
            self.failed = True
            logger.warning("Curiosity receipt unavailable for indexing")
            return
        try:
            self.desk.store.record_investigation(receipt, observed=observed)
            self.observed |= observed
        except sqlite3.Error:
            self.failed = True
            logger.warning("Curiosity receipt index unavailable")
