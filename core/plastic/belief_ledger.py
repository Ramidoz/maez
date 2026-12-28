"""Slice 5B. Append-only hypotheses and independent observations (ADR 0012/0024).

The Python writer is a trusted host boundary, never a tool schema. A source is
scored once per question, on its first prediction committed before the answer
was known. Later observations may revise standing without manufacturing more
trials. A self-selected check settles the claim without scoring the source.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
import fcntl
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from types import MappingProxyType

_DOMAINS = {"personal_testimony", "verifiable_world", "self_observation"}
_VERIFIERS = {"tool_execution", "workshop_experiment", "empirical_sensor", "external_check"}
_VERDICTS = {"confirmed", "refuted", "inconclusive"}
_KIND = re.compile(r"[a-z][a-z0-9_.:-]{0,95}")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _receipt(topic, verifier, observed_truth, self_selected):
    """One measurement can settle competing predictions of one answer."""
    answer = digest(observed_truth) if observed_truth is not None else None
    return topic, verifier, answer, self_selected


def _text(value, limit=512):
    if type(value) is not str or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("Invalid belief field")
    return value


@dataclass(frozen=True)
class Calibration:
    trials: int = 0
    correct: int = 0
    squared_error: float = 0.0

    @property
    def accuracy(self) -> float:
        """Beta(1,1) posterior predictive accuracy, identical prior for every source."""
        return (1 + self.correct) / (2 + self.trials)

    @property
    def brier(self) -> float | None:
        return self.squared_error / self.trials if self.trials else None

    def observe(self, right):
        return Calibration(
            self.trials + 1,
            self.correct + int(right),
            self.squared_error + (self.accuracy - int(right)) ** 2,
        )


@dataclass(frozen=True)
class Claim:
    claim_id: int
    topic: str  # digest, never the raw key
    content_hash: str
    domain: str
    source_kind: str
    memory_id: str | None
    prior_confidence: float
    confidence: float
    eligible: bool
    predicate: str
    status: str = "unverified"
    superseded_by: int | None = None
    verification_seq: int | None = None
    source_accuracy: float = 0.5
    forecast_open: bool = False
    answer_hash: str | None = None

    def matches(self, content: str) -> bool:
        return type(content) is str and digest(content) == self.content_hash


class _Projection:
    """Writer-local indices. Only immutable, content-free snapshots escape."""

    def __init__(self):
        self.seq = 0
        self.revision_seq = 0
        self.claims = {}
        self.memories = {}
        self.topics = {}
        self.origins = set()
        self.by_origin = {}
        self.claim_origins = {}
        self.topics_by_ref = {}
        self.receipts = {}
        self.checked = set()
        self.answered = set()
        self.predicted = set()
        self.calibration = {}

    def _first_origin_prediction(self, topic, mid, origin):
        """Reserve one forecast per known source, even across retellings."""
        refs = set()
        ref = origin
        while ref is not None and ref not in refs:
            refs.add(ref)
            ref = self.claim_origins.get(self.memories.get(ref))
        if mid is not None:
            refs.add(mid)
        first = all(topic not in self.topics_by_ref.get(ref, ()) for ref in refs)
        # If a previous forecast cited this memory before its source was
        # recorded, carry that reservation up the newly disclosed chain.
        prior = self.topics_by_ref.get(mid, ())
        for ref in refs:
            topics = self.topics_by_ref.setdefault(ref, set())
            topics.update(prior)
            topics.add(topic)
        return first

    def apply(self, seq, event):
        self.seq = seq
        if event["kind"] == "claim":
            domain, source = event["domain"], event["source_kind"]
            predicate = event["predicate"]
            topic = digest(json.dumps([domain, predicate, event["topic_key"]]))
            key = (topic, source)
            mid = event["source_memory_id"]
            origin = event["source_ref"]
            first_origin = self._first_origin_prediction(topic, mid, origin)
            eligible = (
                domain == "verifiable_world"
                and topic not in self.answered
                and key not in self.predicted
                and first_origin
            )
            self.predicted.add(key)
            self.claim_origins[seq] = origin
            self.claims[seq] = Claim(
                seq,
                topic,
                digest(event["claim_text"]),
                domain,
                source,
                mid,
                event["prior_confidence"],
                event["prior_confidence"],
                eligible,
                predicate,
            )
            if origin:
                self.origins.add(origin)
                if not mid:
                    self.by_origin[topic, source, origin] = seq
            # Only a distinct conflicting answer is a development. Replaying
            # the same claim or adding a first claim is not a contradiction.
            if domain == "verifiable_world" and source != "external_web":
                answers = {
                    c.answer_hash or c.content_hash
                    for i in self.topics.get(topic, ())
                    if (c := self.claims[i]).source_kind != "external_web" and c.status != "refuted"
                }
                if answers and self.claims[seq].content_hash not in answers:
                    self.revision_seq = seq
            self.topics.setdefault(topic, []).append(seq)
            if mid:
                self.memories[mid] = seq
            return

        cid, ref, verdict = event["claim_id"], event["evidence_ref"], event["verdict"]
        old = self.claims[cid]
        self.checked.add((cid, ref))
        measurement = _receipt(
            old.topic, event["verifier_kind"], event["observed_truth"], event.get("self_selected", False)
        )
        first_seen, original = self.receipts.setdefault(ref, (seq, measurement))
        if verdict == "inconclusive":
            if event["observed_truth"] is not None:
                # An answer can be disclosed even when it settles no claim.
                self.answered.add(old.topic)
            return
        right = verdict == "confirmed"
        # Selection is recorded with the measurement, so pre-existing claims
        # and outstanding recall forecasts obey the same rule on replay.
        eligible = (
            old.eligible
            and old.verification_seq is None
            and not event.get("self_selected", False)
            and cid < first_seen
            and measurement == original
        )
        if eligible:
            # Keep the aggregate for inspection only. A correct time-zone
            # calculation is not evidence of reliability at unrelated tasks.
            for key in ((old.source_kind, None), (old.source_kind, old.predicate)):
                self.calibration[key] = self.calibration.get(key, Calibration()).observe(right)
        self.answered.add(old.topic)
        if (old.domain == "verifiable_world" and old.source_kind != "external_web"
                and (verdict != old.status or event["superseding_claim_id"] != old.superseded_by)):
            self.revision_seq = seq
        self.claims[cid] = replace(
            old,
            status=verdict,
            confidence=float(right),
            eligible=eligible,
            answer_hash=digest(event["observed_truth"])
            if right and event["observed_truth"]
            else None,
            verification_seq=seq,
            superseded_by=event["superseding_claim_id"],
        )

    def publish(self):
        claims, conflicts = {}, []
        for topic, ids in self.topics.items():
            group = [self.claims[i] for i in ids]
            # Never point a correction at raw web prose. Several witnesses
            # may independently confirm the same answer in different words.
            safe = [c for c in group if c.source_kind != "external_web"]
            confirmed = {
                c.claim_id: c.answer_hash or c.content_hash for c in safe if c.status == "confirmed"
            }
            unique = len(set(confirmed.values())) == 1
            answers = {c.answer_hash or c.content_hash for c in safe if c.status != "refuted"}
            if len(answers) > 1 and group[0].domain == "verifiable_world":
                conflicts.append((topic[:16], len(answers)))
            for c in group:
                link = c.superseded_by if c.superseded_by in confirmed else None
                if c.status == "refuted" and link is None and unique:
                    # The implicit correction must obey the same content
                    # identity restriction as an explicit supersession.
                    link = next((i for i in reversed(confirmed)
                                 if self.claims[i].content_hash != c.content_hash), None)
                p = self.calibration.get((c.source_kind, c.predicate), Calibration()).accuracy
                if c.domain != "verifiable_world":
                    p = 0.5
                claims[c.claim_id] = replace(
                    c,
                    superseded_by=link,
                    source_accuracy=p,
                    forecast_open=c.eligible and topic not in self.answered,
                )
        return (
            claims,
            MappingProxyType({k: claims[i] for k, i in self.memories.items()}),
            dict(self.calibration),
            tuple(conflicts),
            self.revision_seq,
        )


class BeliefLedger:
    def __init__(self, *, db_path: Path | None = None):
        live_startup = db_path is None
        if db_path is None:
            from core.plastic.bridge import DEFAULT_STATE_DIR, live_plastic_active

            if not live_plastic_active():
                raise RuntimeError("An isolated belief database is required outside live mode")
            db_path = DEFAULT_STATE_DIR / "belief_ledger.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        # A competing writer must not hang daemon startup. The caller can
        # fall back to ordinary recall without modifying the busy ledger.
        with (
            self._lock,
            self._file_lock(blocking=not live_startup),
            closing(self._connect()) as con,
        ):
            con.executescript("""
                CREATE TABLE IF NOT EXISTS belief_events(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at REAL NOT NULL, payload TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS belief_no_update BEFORE UPDATE ON belief_events
                  BEGIN SELECT RAISE(ABORT, 'append only'); END;
                CREATE TRIGGER IF NOT EXISTS belief_no_delete BEFORE DELETE ON belief_events
                  BEGIN SELECT RAISE(ABORT, 'append only'); END;
            """)
            self._state = _Projection()
            self._snapshot = self._state.publish()
            self._catch_up(con)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA recursive_triggers=ON")
        except sqlite3.Error:
            db.close()
            raise
        return db

    @contextmanager
    def _file_lock(self, *, blocking=True):
        if getattr(self._local, "held", False):
            yield
            return
        with self.db_path.with_suffix(".lock").open("a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            self._local.held = True
            try:
                yield
            finally:
                self._local.held = False
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _catch_up(self, con):
        start = self._state.seq
        for seq, payload in con.execute(
            "SELECT seq,payload FROM belief_events WHERE seq>? ORDER BY seq", (start,)
        ):
            self._state.apply(seq, json.loads(payload))
        if start != self._state.seq:
            self._snapshot = self._state.publish()

    def rebuild_from_ledger(self):
        with self._lock, self._file_lock(), closing(self._connect()) as con:
            state = _Projection()
            for seq, payload in con.execute("SELECT seq,payload FROM belief_events ORDER BY seq"):
                state.apply(seq, json.loads(payload))
            self._snapshot = state.publish()
            self._state = state
            return state.seq

    @contextmanager
    def _writer(self):
        with self._lock, self._file_lock(), closing(self._connect()) as con:
            with con:
                con.execute("BEGIN IMMEDIATE")
                self._catch_up(con)
                yield con
            self._catch_up(con)  # publish only after COMMIT succeeds

    @staticmethod
    def _append(con, **event):
        return con.execute(
            "INSERT INTO belief_events(recorded_at,payload) VALUES(?,?)",
            (time.time(), json.dumps(event, sort_keys=True, allow_nan=False)),
        ).lastrowid

    def record_claim(
        self,
        topic_key,
        claim_text,
        *,
        domain,
        source_kind,
        source_memory_id=None,
        prior_confidence=0.5,
        source_ref=None,
        predicate="general",
    ) -> int:
        topic_key = _text(topic_key).strip()
        _text(claim_text, 4096)
        if (
            domain not in _DOMAINS
            or not _KIND.fullmatch(_text(source_kind))
            or not _KIND.fullmatch(_text(predicate))
        ):
            raise ValueError("Invalid domain or source")
        if (
            type(prior_confidence) not in (int, float)
            or not math.isfinite(prior_confidence)
            or not 0 <= prior_confidence <= 1
        ):
            raise ValueError("Invalid confidence")
        if source_memory_id is not None:
            if _text(source_memory_id) != source_memory_id.strip():
                raise ValueError("Invalid memory identity")
        if source_ref is not None:
            source_ref = _text(source_ref).strip()
        topic = digest(json.dumps([domain, predicate, topic_key]))
        with self._writer() as con:
            if source_memory_id in self._state.receipts or source_ref in self._state.receipts:
                raise ValueError("Source already bound to a verification")
            current = self.get_memory_epistemic(source_memory_id)
            if source_memory_id is None and source_ref is not None:
                current = self.get_claim(
                    self._state.by_origin.get((topic, source_kind, source_ref))
                )
            if current:
                if self._state.claim_origins[current.claim_id] != source_ref:
                    raise ValueError("Memory already bound to a different source")
                if (current.domain, current.topic, current.content_hash, current.source_kind) != (
                    domain,
                    topic,
                    digest(claim_text),
                    source_kind,
                ):
                    raise ValueError("Memory already bound to a different claim")
                return current.claim_id
            return self._append(
                con,
                kind="claim",
                topic_key=topic_key,
                claim_text=claim_text,
                domain=domain,
                predicate=predicate,
                source_kind=source_kind,
                source_memory_id=source_memory_id,
                source_ref=source_ref,
                prior_confidence=float(prior_confidence),
            )

    def record_verification(
        self,
        claim_id,
        *,
        verdict,
        verifier_kind,
        evidence_ref,
        observed_truth=None,
        superseding_claim_id=None,
        self_selected: bool = False,
    ) -> bool:
        """Host evidence only. Neither the verifier, a verdict nor an ID is a model argument."""
        if (
            type(claim_id) is not int
            or type(self_selected) is not bool
            or type(verifier_kind) is not str
            or verifier_kind not in _VERIFIERS
            or type(verdict) is not str
            or verdict not in _VERDICTS
            or type(evidence_ref) is not str
            or not evidence_ref.strip()
            or len(evidence_ref) > 512
            or evidence_ref != evidence_ref.strip()
            or "\0" in evidence_ref
        ):
            return False
        if observed_truth is not None:
            if type(observed_truth) in (int, float, bool):
                observed_truth = json.dumps(observed_truth, allow_nan=False)
            _text(observed_truth, 4096)
        with self._writer() as con:
            c = self.get_claim(claim_id)
            if (
                not c
                or c.domain == "personal_testimony"
                or c.source_kind == verifier_kind
                or evidence_ref in self._state.origins
                or evidence_ref in self._state.memories
                or (claim_id, evidence_ref) in self._state.checked
            ):
                return False
            existing = self._state.receipts.get(evidence_ref)
            if existing and existing[1] != _receipt(c.topic, verifier_kind, observed_truth, self_selected):
                return False
            if superseding_claim_id is not None:
                if type(superseding_claim_id) is not int:
                    return False
                other = self.get_claim(superseding_claim_id)
                if (
                    verdict != "refuted"
                    or not other
                    or other.claim_id == claim_id
                    or other.source_kind == "external_web"
                    or other.content_hash == c.content_hash
                    or other.topic != c.topic
                    or other.status != "confirmed"
                ):
                    return False
            self._append(
                con,
                kind="verification",
                claim_id=claim_id,
                verdict=verdict,
                verifier_kind=verifier_kind,
                evidence_ref=evidence_ref,
                observed_truth=observed_truth,
                superseding_claim_id=superseding_claim_id,
                self_selected=self_selected,
            )
            return True

    @property
    def revision_seq(self) -> int:
        """Last committed world-belief change, including refuted predictions."""
        return self._snapshot[4]

    def get_claim(self, claim_id):
        return self._snapshot[0].get(claim_id) if type(claim_id) is int else None

    def snapshot_memory_epistemic(self):
        return self._snapshot[1]

    def get_memory_epistemic(self, memory_id):
        return self._snapshot[1].get(memory_id)

    def source_calibration(self, source_kind, *, predicate=None):
        return self._snapshot[2].get((source_kind, predicate), Calibration())

    def unresolved_conflicts(self, limit=8):
        return self._snapshot[3][: max(0, min(32, int(limit)))]


def get_live_belief_ledger():
    from core.plastic.recall_ranker import get_live_recall_ranker

    ranker = get_live_recall_ranker()
    return ranker.belief_ledger if ranker is not None else None
