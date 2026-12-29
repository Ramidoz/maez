"""Slice 5B. Append-only hypotheses and independent observations (ADR 0012/0024).

The Python writer is a trusted host boundary, never a tool schema. A source is
scored once per question, on its first prediction committed before the answer
was known. Later observations may revise standing without manufacturing more
trials. A self-selected check settles the claim without scoring the source.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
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

_DOMAINS = {"personal_testimony", "verifiable_world", "self_observation", "owner_consent"}
_NONFACT = {
    "owner_testimony": "personal_testimony",
    "owner_consent": "owner_consent",
    "maez_reflection": "self_observation",
}
_OBSERVATIONS = {"independent_observation", "experienced_consequence"}
# Origins of *predictions*, never evidence classes. Only a separate verification
# can establish a fact. The native read predictor uses the private writer.
_WORLD_PREDICTORS = frozenset({"peer", "maez_self", "workshop", "tool_witness", "external_web"})
_READ = "workshop_forecast"
_READ_PREDICATE = "workshop_read.completed"
_READ_WINDOW = 5
_READ_TTL = 7 * 86400
_VERIFIERS = {"tool_execution", "workshop_experiment", "empirical_sensor", "external_check"}
_VERDICTS = {"confirmed", "refuted", "inconclusive"}
_KIND = re.compile(r"[a-z][a-z0-9_.:-]{0,95}")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _receipt(topic, verifier, observed_truth, self_selected):
    """One measurement can settle competing predictions of one answer."""
    answer = digest(observed_truth) if observed_truth is not None else None
    return topic, verifier, answer, self_selected


def _scalar_hash(value):
    """Compare exact JSON numbers and booleans independently of receipt wording."""
    text = (value or "").strip()
    if text in ("true", "false"):
        return digest(text)
    if not _NUMBER.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number:
        return digest("0")
    if abs(number.adjusted()) > 4096:  # never expand an unbounded exponent
        return digest(text)
    canonical = format(number, "f")
    if "." in canonical:
        canonical = canonical.rstrip("0").rstrip(".")
    return digest(canonical)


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
    has_scalar_answer: bool = False

    @property
    def evidence_class(self):
        # A hypothesis alone is not an observation. Historical source labels
        # cannot mint either kind of receipt on replay.
        if self.source_kind == "owner" and self.domain == "personal_testimony":
            return "owner_testimony"
        if self.source_kind in _NONFACT:
            if _NONFACT[self.source_kind] != self.domain:
                return None
            if self.source_kind == "owner_consent" and not (
                self.matches("granted") or self.matches("denied")
            ):
                return None
            return self.source_kind
        if (
            self.domain == "verifiable_world"
            and self.source_kind != "external_web"
            and self.status in ("confirmed", "refuted")
        ):
            return "independent_observation"
        return None

    def matches(self, content: str) -> bool:
        return type(content) is str and digest(content) == self.content_hash


@dataclass(frozen=True)
class ReadChoice:
    """Only opaque action signatures. No paths, owner text or file contents."""

    topics: tuple[str, ...]
    probabilities: tuple[float, ...]
    support: tuple[int, ...]
    selected: int
    cutoff: int
    mentions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class _Sample:
    at: float
    attempt: int  # committed forecast sequence, even when the clock has not ticked
    completed: bool
    root: str
    fingerprint: str


@dataclass(frozen=True)
class _Snapshot:
    claims: dict
    memories: MappingProxyType
    calibration: dict
    conflicts: tuple
    revision: int
    outreach_revision: int
    subjects: dict
    samples: dict
    seq: int

    def recent(self, topic, now):
        samples = self.samples.get(topic, ())
        # Do not project the latest standing from the future on clock rollback.
        if not samples or samples[-1].at > now:
            return ()
        return tuple(s for s in samples if now - s.at <= _READ_TTL)


def _reliability(samples):
    return Calibration(trials=len(samples), correct=sum(s.completed for s in samples)).accuracy


class _Projection:
    """Writer-local indices. Only immutable, content-free snapshots escape."""

    def __init__(self):
        self.seq = 0
        self.revision_seq = 0
        self.outreach_revision_seq = 0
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
        self.subjects = {}
        self.read_claims = {}
        self.read_samples = {}
        self.read_roots = set()
        self.pending_reads = {}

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

    def _confirmed(self, ids):
        """Only measured answers compete when a proposition has scalar readings."""
        checked = [
            c
            for i in ids
            if (c := self.claims[i]).source_kind != "external_web" and c.status == "confirmed"
        ]
        measured = {c.content_hash for c in checked if c.has_scalar_answer}
        return {
            c.claim_id: c.answer_hash or c.content_hash
            for c in checked
            if c.has_scalar_answer or c.content_hash not in measured
        }

    def _correction(self, claim, confirmed):
        if claim.status != "refuted":
            return None
        if claim.superseded_by in confirmed:
            return claim.superseded_by
        if len(set(confirmed.values())) == 1:
            return next(
                (
                    i
                    for i in reversed(confirmed)
                    if self.claims[i].content_hash != claim.content_hash
                ),
                None,
            )
        return None

    def apply(self, seq, event):
        self.seq = seq
        if event["kind"] == "read_forecast":
            root = event["root"]
            self.read_roots.add(root)
            self.pending_reads[root] = (seq, event)
            return
        if event["kind"] == "claim":
            domain, source = event["domain"], event["source_kind"]
            predicate = event["predicate"]
            if (
                domain == "verifiable_world"
                and source not in _WORLD_PREDICTORS
                and (source, predicate) != (_READ, _READ_PREDICATE)
            ):
                # Retain historical IDs and source bindings without letting a
                # legacy free-form producer compete with factual predictions.
                domain = "personal_testimony" if source == "owner" else "unclassified"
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
            self.subjects.setdefault(digest(event["topic_key"]), []).append(seq)
            if source == _READ and predicate == _READ_PREDICATE:
                self.read_claims[event["topic_key"]] = seq
            if origin:
                self.origins.add(origin)
                if not mid:
                    self.by_origin[topic, source, origin] = seq
            # Only a distinct conflicting answer is a development. Replaying
            # the same claim or adding a first claim is not a contradiction.
            if domain == "verifiable_world" and source != "external_web":
                answers = {
                    identity
                    for i in self.topics.get(topic, ())
                    if (c := self.claims[i]).source_kind != "external_web" and c.status != "refuted"
                    for identity in (c.content_hash, c.answer_hash or c.content_hash)
                }
                if answers and self.claims[seq].content_hash not in answers:
                    self.revision_seq = self.outreach_revision_seq = seq
            self.topics.setdefault(topic, []).append(seq)
            if mid:
                self.memories[mid] = seq
            return

        cid, ref, verdict = event["claim_id"], event["evidence_ref"], event["verdict"]
        old = self.claims[cid]
        if "consequence" in event:
            consequence = event["consequence"]
            attempt, forecast = self.pending_reads.pop(ref)
            key = forecast["topics"][forecast["selected"]]
            samples = self.read_samples.get(key, ())
            sample = _Sample(
                consequence["ended_at"],
                attempt,
                verdict == "confirmed",
                ref,
                forecast["fingerprint"],
            )
            self.read_samples[key] = (*samples, sample)[-_READ_WINDOW:]
        self.checked.add((cid, ref))
        measurement = _receipt(
            old.topic,
            event["verifier_kind"],
            event["observed_truth"],
            event.get("self_selected", False),
        )
        first_seen, original = self.receipts.setdefault(ref, (seq, measurement))
        if old.domain in {"unclassified", "personal_testimony", "owner_consent"}:
            return  # preserve the receipt reservation, never score or revise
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
        # Receipts retain their exact hashes. A scalar measurement can change
        # independently of the verdict. Prose alone cannot establish that.
        previous = old
        if old.status == "unverified":
            previous = max(
                (
                    c
                    for i in self.topics[old.topic]
                    if (c := self.claims[i]).source_kind != "external_web"
                    and c.content_hash == old.content_hash
                    and c.status == verdict
                ),
                key=lambda c: (c.has_scalar_answer, c.verification_seq),
                default=old,
            )
        answer = _scalar_hash(event["observed_truth"])
        # A prose recheck preserves this claim's own measurement. It cannot
        # borrow a scalar from another source that predicted the same thing.
        if answer is not None:
            measured = True
        elif old.status == verdict:
            answer, measured = old.answer_hash, old.has_scalar_answer
        else:
            measured = False
            answer = (
                previous.answer_hash
                if previous.status == verdict and not previous.has_scalar_answer
                else measurement[2]
            )
        revised = replace(
            old,
            status=verdict,
            confidence=float(right),
            eligible=eligible,
            answer_hash=answer if right else None,
            has_scalar_answer=right and measured,
            verification_seq=seq,
            superseded_by=event["superseding_claim_id"],
        )
        changed = previous.status != verdict or (
            revised.has_scalar_answer
            and (previous.answer_hash or previous.content_hash)
            != (revised.answer_hash or revised.content_hash)
        )
        if not changed and previous.superseded_by != revised.superseded_by:
            confirmed = self._confirmed(self.topics[old.topic])
            changed = self._correction(previous, confirmed) != self._correction(revised, confirmed)
        if changed and old.domain == "verifiable_world" and old.source_kind != "external_web":
            self.revision_seq = seq
            # A first default read establishes a baseline. Preserve any earlier
            # contradiction until the daemon consumes it, even across replay.
            if old.source_kind != _READ or previous.status != "unverified":
                self.outreach_revision_seq = seq
        self.claims[cid] = revised

    def publish(self):
        claims, conflicts = {}, []
        for topic, ids in self.topics.items():
            group = [self.claims[i] for i in ids]
            # Never point a correction at raw web prose. Several witnesses
            # may independently confirm the same answer in different words.
            safe = [c for c in group if c.source_kind != "external_web"]
            confirmed = self._confirmed(ids)
            # A rephrasing can agree, but two different measured answers to
            # identical claim text must remain visible until they converge.
            verified_text = {c.content_hash for c in safe if c.claim_id in confirmed}
            answers = set(confirmed.values()) | {
                c.content_hash
                for c in safe
                if c.status == "unverified" and c.content_hash not in verified_text
            }
            if len(answers) > 1 and group[0].domain == "verifiable_world":
                conflicts.append((topic[:16], len(answers)))
            for c in group:
                link = self._correction(c, confirmed)
                p = self.calibration.get((c.source_kind, c.predicate), Calibration()).accuracy
                if c.domain != "verifiable_world":
                    p = 0.5
                claims[c.claim_id] = replace(
                    c,
                    superseded_by=link,
                    source_accuracy=p,
                    forecast_open=c.eligible and topic not in self.answered,
                )
        return _Snapshot(
            claims,
            MappingProxyType({k: claims[i] for k, i in self.memories.items()}),
            dict(self.calibration),
            tuple(conflicts),
            self.revision_seq,
            self.outreach_revision_seq,
            {key: tuple(ids) for key, ids in self.subjects.items()},
            dict(self.read_samples),
            self.seq,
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

    def _connect(self, *, timeout=5):
        db = sqlite3.connect(self.db_path, timeout=timeout, isolation_level=None)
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
    def _writer(self, *, blocking=True):
        if not self._lock.acquire(blocking=blocking):
            raise BlockingIOError("busy belief ledger")
        try:
            with (
                self._file_lock(blocking=blocking),
                closing(self._connect(timeout=5 if blocking else 0)) as con,
            ):
                with con:
                    con.execute("BEGIN IMMEDIATE")
                    self._catch_up(con)
                    yield con
                self._catch_up(con)  # publish only after COMMIT succeeds
        finally:
            self._lock.release()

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
            source_kind in _OBSERVATIONS
            or (domain == "verifiable_world" and source_kind not in _WORLD_PREDICTORS)
            or source_kind == _READ
            or predicate == _READ_PREDICATE
            or _NONFACT.get(source_kind, domain) != domain
            or (
                domain == "owner_consent"
                and (source_kind != "owner_consent" or claim_text not in ("granted", "denied"))
            )
        ):
            raise ValueError("Evidence must come from its own producer")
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
            if any(
                ref in self._state.receipts or ref in self._state.read_roots
                for ref in (source_memory_id, source_ref)
            ):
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
                or c.domain in {"unclassified", "personal_testimony", "owner_consent"}
                or c.source_kind in _NONFACT
                or c.source_kind == _READ
                or evidence_ref in self._state.read_roots
                or c.source_kind == verifier_kind
                or evidence_ref in self._state.origins
                or evidence_ref in self._state.memories
                or (claim_id, evidence_ref) in self._state.checked
            ):
                return False
            existing = self._state.receipts.get(evidence_ref)
            if existing and existing[1] != _receipt(
                c.topic, verifier_kind, observed_truth, self_selected
            ):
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
        return self._snapshot.revision

    @property
    def outreach_revision_seq(self) -> int:
        """Last development eligible for outreach, excluding initial read calibration."""
        return self._snapshot.outreach_revision

    def get_claim(self, claim_id):
        return self._snapshot.claims.get(claim_id) if type(claim_id) is int else None

    def snapshot_memory_epistemic(self):
        return self._snapshot.memories

    def get_memory_epistemic(self, memory_id):
        return self._snapshot.memories.get(memory_id)

    def source_calibration(self, source_kind, *, predicate=None):
        return self._snapshot.calibration.get((source_kind, predicate), Calibration())

    def unresolved_conflicts(self, limit=8):
        return self._snapshot.conflicts[: max(0, min(32, int(limit)))]

    def evidence_for(self, topic_key, *, read_only=False, read_receipt=None):
        """Content-free, by subject across domains. Consent here is historical only."""
        snapshot = self._snapshot
        view = {
            kind: [] for kind in (*_NONFACT, "independent_observation", "experienced_consequence")
        }
        samples = snapshot.recent(topic_key, time.time())
        if read_receipt is not None and (
            not samples or (samples[-1].root, samples[-1].fingerprint) != read_receipt
        ):
            return view
        for cid in snapshot.subjects.get(digest(topic_key), ()):
            c = snapshot.claims[cid]
            kind = c.evidence_class
            if not kind:
                continue
            if (
                read_only
                and kind == "independent_observation"
                and (c.source_kind != _READ or c.predicate != _READ_PREDICATE or not samples)
            ):
                continue
            item = {"claim_id": cid}
            if kind == "owner_consent":
                item["decision"] = "granted" if c.matches("granted") else "denied"
            elif kind == "independent_observation":
                item.update(predicate=c.predicate, status=c.status, superseded_by=c.superseded_by)
            else:
                item["standing"] = "provisional" if kind == "maez_reflection" else "attributed"
            view[kind].append(item)
        if samples:
            view["experienced_consequence"].append(
                {
                    "last_outcome": "completed" if samples[-1].completed else "missing",
                    "probability": _reliability(samples),
                    "support": len(samples),
                }
            )
        return view

    def read_choice(self, topics):
        """Default read, last five acknowledged outcomes within seven days.

        Each path has the same Beta(1,1) prior. Break ties by oldest attempt,
        preserving nomination order for equally unknown paths. No passive probes.
        """
        snapshot, now = self._snapshot, time.time()
        windows = [snapshot.recent(topic, now) for topic in topics]
        probabilities = tuple(map(_reliability, windows))
        support = tuple(map(len, windows))
        selected = min(
            range(len(topics)),
            key=lambda i: (-probabilities[i], windows[i][-1].attempt if windows[i] else 0),
        )
        return ReadChoice(tuple(topics), probabilities, support, selected, snapshot.seq)

    def _seal_read(self, root, fingerprint, choice, provenance):
        """Host only. Reserve the root even if the action never returns."""
        with self._writer(blocking=False) as con:
            if (
                root in self._state.read_roots
                or root in self._state.receipts
                or root in self._state.memories
                or root in self._state.origins
            ):
                return None
            # A named path links back to what the owner actually said in the
            # ordinary interaction. A mention asserts no opinion or permission.
            # Keep only the source ID, once per distinct statement and subject.
            for subject, source_id in choice.mentions:
                predicate = "workshop_read.mention"
                key = digest(json.dumps(["personal_testimony", predicate, subject]))
                if (
                    subject in choice.topics
                    and source_id not in self._state.receipts
                    and (key, "owner_testimony", source_id) not in self._state.by_origin
                ):
                    self._append(
                        con,
                        kind="claim",
                        topic_key=subject,
                        claim_text=source_id,
                        domain="personal_testimony",
                        predicate=predicate,
                        source_kind="owner_testimony",
                        source_memory_id=None,
                        source_ref=source_id,
                        prior_confidence=0.5,
                    )
            topic = choice.topics[choice.selected]
            cid = self._state.read_claims.get(topic)
            if cid is None:
                cid = self._append(
                    con,
                    kind="claim",
                    topic_key=topic,
                    claim_text="default workshop read completed",
                    domain="verifiable_world",
                    predicate=_READ_PREDICATE,
                    source_kind=_READ,
                    source_memory_id=None,
                    source_ref=None,
                    prior_confidence=0.5,
                )
            return self._append(
                con,
                kind="read_forecast",
                rule="workshop_read.v2",
                claim_id=cid,
                root=root,
                fingerprint=fingerprint,
                provenance=provenance,
                sealed_at=time.time(),
                topics=choice.topics,
                selected=choice.selected,
                cutoff=choice.cutoff,
                probabilities=choice.probabilities,
                support=choice.support,
            )

    def _settle_read(self, forecast_id, receipt, outcome):
        """One atomic verification and consequence. Only the selected read was observed."""
        root = receipt["execution_root_id"]
        with self._writer(blocking=False) as con:
            pending = self._state.pending_reads.get(root)
            if not pending or pending[0] != forecast_id:
                return None
            _, f = pending
            index = f["selected"]
            topic = f["topics"][index]
            samples = self._state.read_samples.get(topic)
            if (
                f["fingerprint"] != receipt["execution_fingerprint"]
                or f["provenance"] != receipt["provenance_class"]
                or f["sealed_at"] > receipt["started_at"]
                or (samples and samples[-1].at > receipt["ended_at"])
            ):
                return None
            p = f["probabilities"][index]
            ok = outcome == "completed"
            consequence = dict(
                evidence_class="experienced_consequence",
                forecast_id=forecast_id,
                execution_root_id=root,
                topic=topic,
                probability=p,
                squared_error=(p - int(ok)) ** 2,
                outcome=outcome,
                duration_ms=receipt["duration_ms"],
                ended_at=receipt["ended_at"],
            )
            self._append(
                con,
                kind="verification",
                evidence_class="independent_observation",
                claim_id=f["claim_id"],
                evidence_ref=root,
                verifier_kind="tool_execution",
                observed_truth=outcome,
                verdict="confirmed" if ok else "refuted",
                superseding_claim_id=None,
                self_selected=True,
                consequence=consequence,
            )
            return consequence


def get_live_belief_ledger():
    from core.plastic.recall_ranker import get_live_recall_ranker

    ranker = get_live_recall_ranker()
    return ranker.belief_ledger if ranker is not None else None
