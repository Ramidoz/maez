"""Append-only, speaker-scoped referents for owner corrections (ADR 0019/0024/0039).

The host authenticates the owner and records delivered picks. Only corrections
change standing. A reader can hold one immutable snapshot across lookup and
resolution, including while a different turn is committing a correction.

Span bookmarks (``SpanAdvice``) sit beside standing, never in it: their own
append-only table in the same file, their own sequence, zero weight, and no
owner text. A corrupt bookmark row is quarantined and counted on replay; it
can never stop corrections from loading.
"""

from calendar import monthrange
from collections.abc import Collection, Iterable, Mapping
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from types import MappingProxyType
from typing import Any, Literal
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA_VERSION = 1
CUE_NORM_VERSION = 1
_EDGE = " \"'‘’“”«»‹›.,;:!?…。！？"


def meaning_ledger_enabled() -> bool:
    try:
        from core.infra.env_flags import strict_env_flag
    except ModuleNotFoundError as exc:
        if exc.name != "core":
            raise
        # An isolated (-I -S) interpreter has no checkout on sys.path.
        # Use the same stdlib-only parser without importing the package.
        from runpy import run_path

        path = Path(__file__).resolve().parents[1] / "infra" / "env_flags.py"
        strict_env_flag = run_path(str(path))["strict_env_flag"]
    return strict_env_flag("MAEZ_MEANING_LEDGER")


def _live_path() -> Path | None:
    # The host loads the bridge. Never import the model stack to check a flag
    # in a standalone replay process.
    bridge = sys.modules.get("core.plastic.bridge")
    if bridge is not None and bridge.live_plastic_active() and meaning_ledger_enabled():
        return bridge.DEFAULT_STATE_DIR / "meaning_ledger.db"
    return None


def _text(value: str) -> str:
    if type(value) is not str or not value.strip() or "\0" in value:
        raise ValueError("expected nonempty text without NUL")
    return value


def _scope(value: str) -> str:
    if _text(value) != "standing":
        if not value.startswith("occasion:"):
            raise ValueError("expected standing or occasion:<tag>")
        _text(value.removeprefix("occasion:"))
    return value


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).casefold()
    return " ".join(unicodedata.normalize("NFC", folded).split()).strip(_EDGE)


def cue_key(text: str) -> str:
    if len(_text(text)) > 512:
        raise ValueError("cue exceeds 512 characters")
    return _text(_normalize(text))


def _word_char(char: str) -> bool:
    # Python's \w omits marks, including spacing vowel signs.
    return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")


def _matches(query_text: str, keys: Iterable[str]) -> tuple[str, ...]:
    if type(query_text) is not str or "\0" in query_text:
        raise ValueError("invalid query")
    query = _normalize(query_text)
    # Longest first even when a shorter overlapping phrase begins earlier.
    occupied = bytearray(len(query))
    chosen = []
    present = {key for key in keys if key in query}
    for key in sorted(present, key=lambda k: (-len(k), k)):
        start = query.find(key)
        while start >= 0:
            end = start + len(key)
            if (
                (start == 0 or not _word_char(query[start - 1]))
                and (end == len(query) or not _word_char(query[end]))
                and not any(occupied[start:end])
            ):
                occupied[start:end] = b"\1" * len(key)
                chosen.append((start, key))
            # An occupied occurrence can overlap a later, free one.
            start = query.find(key, start + 1)
    return tuple(dict.fromkeys(key for _, key in sorted(chosen)))


def match_cues(query_text: str, cues: Iterable[str]) -> tuple[str, ...]:
    return _matches(query_text, map(cue_key, cues))


@dataclass(frozen=True)
class TargetRef:
    """Identity is (kind, key). Date bounds are frozen delivery metadata."""

    kind: Literal["month", "day", "range", "memory", "episode", "entity"]
    key: str
    start_date: str | None = field(default=None, compare=False)
    end_date: str | None = field(default=None, compare=False)
    tz: str | None = field(default=None, compare=False)

    def __post_init__(self):
        self._validate(check_zone=True)

    @classmethod
    def _from_record(cls, raw: dict) -> "TargetRef":
        """Restore the recorded calendar even if the host lost its timezone data."""
        ref = object.__new__(cls)
        for f in fields(cls):
            object.__setattr__(ref, f.name, raw[f.name])
        ref._validate(check_zone=False)
        return ref

    def _validate(self, *, check_zone: bool) -> None:
        _text(self.key)
        if _text(self.kind) in ("entity", "memory", "episode"):
            if (self.start_date, self.end_date, self.tz) != (None, None, None):
                raise ValueError("non-calendar reference with date metadata")
            return
        if self.kind not in ("month", "day", "range"):
            raise ValueError("unknown reference kind")
        first = date.fromisoformat(_text(self.start_date))
        last = date.fromisoformat(_text(self.end_date))
        if first.isoformat() != self.start_date or last.isoformat() != self.end_date:
            raise ValueError("expected ISO YYYY-MM-DD")
        if first > last:
            raise ValueError("reversed date interval")
        if self.kind == "month":
            end = first.replace(day=monthrange(first.year, first.month)[1])
            if first.day != 1 or last != end or self.key != self.start_date[:7]:
                raise ValueError("month key must cover exactly its calendar month")
        elif self.kind == "day":
            if not self.key == self.start_date == self.end_date:
                raise ValueError("day key must equal both dates")
        elif self.key != f"{self.start_date}..{self.end_date}":
            raise ValueError("range key must equal the inclusive date pair")
        _text(self.tz)
        if not check_zone:
            return
        try:
            ZoneInfo(self.tz)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("unknown time zone") from exc


@dataclass(frozen=True)
class PickReceipt:
    event_id: str
    speaker_id: str
    scope: str
    cue: str
    selected: TargetRef
    alternatives: tuple[TargetRef, ...] = ()
    delivered_ids: tuple[str, ...] = ()
    exchange_ids: tuple[str, ...] = ()
    reply_digest: str = ""
    advice: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class CorrectionEvent:
    event_id: str
    speaker_id: str
    scope: str
    cue: str
    operation: Literal["confirm", "reject", "rebind", "retract"]
    pick_seq: int | None = None
    rejects: tuple[TargetRef, ...] = ()
    binds: TargetRef | None = None
    retracts_seq: int | None = None
    utterance_sha256: str = ""
    rejected_exchange_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdviceEvent:
    event_id: str
    advisor_id: str
    speaker_id: str
    scope: str
    cue: str
    proposed: TargetRef | None
    advice_digest: str
    evidential_weight: float = 0.0


@dataclass(frozen=True)
class Resolution:
    state: Literal["NONE", "BOUND", "REJECTED_ONLY", "SPLIT"]
    matched_cues: tuple[str, ...]
    target: TargetRef | None
    alternatives: tuple[TargetRef, ...]
    rejected: tuple[TargetRef, ...]
    rejected_exchange_ids: tuple[str, ...]
    unavailable: tuple[TargetRef, ...]
    support_seqs: tuple[int, ...]
    disclose_alternative: bool
    ledger_seq: int


@dataclass(frozen=True)
class SpanAdvice:
    """Bookmark one span of a Layer-0 raw document. It carries no owner text.

    ``span_start``/``span_end`` are half-open character offsets into the raw
    document named by ``raw_turn_id``; ``span_sha256`` is the SHA-256 of that
    exact slice encoded as UTF-8. The ledger never sees the document, so it
    cannot check the digest; a reader holding the raw text can.
    """

    event_id: str
    speaker_id: str  # from AuthorityContext / host, never the model
    surface: str
    chat_id: str
    raw_turn_id: str
    span_start: int
    span_end: int
    span_sha256: str
    recorded_at: str  # extended ISO-8601, UTC
    advisor_id: Literal["intake_faculty", "correction_hearing"] = "intake_faculty"
    prior_exchange_id: str | None = None
    relation: Literal["reject", "qualify", "replace", "unspecified"] = "qualify"
    evidential_weight: float = 0.0


# Who may say what. The intake faculty no longer writes bookmarks; its old rows
# remain readable history. The hearing says only that a correction happened.
_SPAN_RELATIONS = {
    "intake_faculty": ("reject", "qualify", "replace"),
    "correction_hearing": ("unspecified",),
}
_SPAN_FIELDS = frozenset(f.name for f in fields(SpanAdvice))
_UTC_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{1,6})?(Z|\+00:00)")


def _ref(value: TargetRef) -> TargetRef:
    if type(value) is not TargetRef:
        raise ValueError("expected TargetRef")
    return value


def _write_ref(value: TargetRef) -> None:
    # A restored reference may come from a different host.
    _ref(value)._validate(check_zone=True)


def _zero_weight(weight) -> None:
    if type(weight) not in (int, float) or weight != 0.0:
        raise ValueError("advice must have zero evidential weight")


def _utc(value: str) -> None:
    # Python's fromisoformat is laxer than ISO-8601 (any separator, 24:00).
    if not _UTC_STAMP.fullmatch(_text(value)):
        raise ValueError("expected an extended ISO-8601 UTC timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("expected an ISO-8601 timestamp") from exc
    if moment.utcoffset() != timedelta(0):
        raise ValueError("expected a UTC timestamp")


def _validate_span(event: SpanAdvice) -> None:
    _zero_weight(event.evidential_weight)
    if type(event.advisor_id) is not str or event.advisor_id not in _SPAN_RELATIONS:
        raise ValueError("unknown span advisor")
    for value in (event.event_id, event.speaker_id, event.surface, event.chat_id):
        _text(value)
    _text(event.raw_turn_id)
    _utc(event.recorded_at)
    start, end = event.span_start, event.span_end
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("expected a nonempty half-open span with 0 <= start < end")
    if type(event.span_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", event.span_sha256):
        raise ValueError("expected a lowercase hex SHA-256 of the span")
    if type(event.relation) is not str or event.relation not in _SPAN_RELATIONS[event.advisor_id]:
        raise ValueError("unknown span relation")
    if event.prior_exchange_id is not None:
        _text(event.prior_exchange_id)


def _span_from_row(event_id: bytes, raw: bytes) -> SpanAdvice | None:
    """A valid bookmark, or None for a row that must be quarantined.

    Both columns arrive as bytes: the driver's own TEXT decoding would raise
    on invalid UTF-8 before this quarantine could see the row.
    """
    if type(event_id) is not bytes or type(raw) is not bytes:
        return None
    try:
        event_id = event_id.decode("utf-8")
        data = json.loads(raw.decode("utf-8"))
        if type(data) is not dict or set(data) != _SPAN_FIELDS or data["event_id"] != event_id:
            return None
        event = SpanAdvice(**data)
        _validate_span(event)
    except (ValueError, TypeError, RecursionError):
        return None
    return event


def _items(values: tuple, check) -> None:
    if type(values) is not tuple:
        raise ValueError("expected tuple")
    for value in values:
        check(value)


def _validate_correction(event: CorrectionEvent) -> None:
    for seq in (event.pick_seq, event.retracts_seq):
        if seq is not None and (type(seq) is not int or not 0 < seq < 2**63):
            raise ValueError("invalid sequence reference")
    _items(event.rejects, _write_ref)
    _items(event.rejected_exchange_ids, _text)
    if event.binds is not None:
        _write_ref(event.binds)
    if event.utterance_sha256 != "" and not re.fullmatch(
        "[0-9a-fA-F]{64}", _text(event.utterance_sha256)
    ):
        raise ValueError("invalid utterance SHA-256")
    # The three columns denote rejection, positive binding, withdrawal.
    expected = {
        "confirm": (False, True, False),
        "reject": (True, False, False),
        "rebind": (True, True, False),
        "retract": (False, False, True),
    }
    shape = bool(event.rejects), event.binds is not None, event.retracts_seq is not None
    if expected.get(_text(event.operation)) != shape or event.binds in event.rejects:
        raise ValueError("inconsistent correction")


@dataclass(frozen=True)
class _Rejection:
    seq: int
    target: TargetRef
    exchanges: tuple[str, ...]


@dataclass(frozen=True)
class _Entry:
    target: TargetRef | None = None
    bind_seq: int | None = None
    negatives: tuple[_Rejection, ...] = ()

    def apply(self, seq: int, event: dict) -> "_Entry":
        # Withdraw only effects still standing. No stack of old winners to pop.
        target, bound = self.target, self.bind_seq
        negatives = list(self.negatives)
        if event["operation"] == "retract":
            withdrawn = event["retracts_seq"]
            if bound == withdrawn:
                target, bound = None, None
            negatives = [n for n in negatives if n.seq != withdrawn]
        else:
            for raw in event["rejects"]:
                rejected = TargetRef._from_record(raw)
                if rejected == target:
                    target, bound = None, None
                ids = list(event["rejected_exchange_ids"])
                if event.get("rejected_pick") == [rejected.kind, rejected.key]:
                    ids.extend(event["pick_exchanges"])
                negatives.append(_Rejection(seq, rejected, tuple(dict.fromkeys(ids))))
            if event["binds"] is not None:
                target, bound = TargetRef._from_record(event["binds"]), seq
                negatives = [n for n in negatives if n.target != target]
        return _Entry(target, bound, tuple(negatives))


_Key = tuple[str, str, str]


@dataclass(frozen=True)
class MeaningSnapshot:
    """ledger_seq is the latest correction sequence, independent of later advice."""

    speaker_id: str
    ledger_seq: int
    entries: Mapping[_Key, _Entry]

    def _namespace(self, speaker_id, scope):
        return (self.speaker_id if speaker_id is None else _text(speaker_id), _scope(scope))

    def lookup_refs(
        self, query_text, *, scope="standing", speaker_id=None
    ) -> tuple[TargetRef, ...]:
        result = self.resolve(query_text, scope=scope, speaker_id=speaker_id)
        if result.target is None:
            return ()
        return (result.target, *result.alternatives)

    def resolve_cue(self, cue, *, scope="standing", speaker_id=None, candidates=None) -> Resolution:
        ns = self._namespace(speaker_id, scope)
        key = cue_key(cue)
        return self._resolve(ns, (key,) if (*ns, key) in self.entries else (), candidates)

    def resolve(
        self, query_text, candidates=None, *, scope="standing", speaker_id=None
    ) -> Resolution:
        """Aggregate the matched cues in this speaker and scope.

        A BOUND target belongs to at least one cue. Another cue may reject
        that same target. Call resolve_cue() for each matched cue on this
        snapshot before attributing any binding or rejection to a phrase.
        """
        ns = self._namespace(speaker_id, scope)
        keys = (cue for who, where, cue in self.entries if (who, where) == ns)
        return self._resolve(ns, _matches(query_text, keys), candidates)

    def _resolve(self, ns, cues, candidates):
        offered = () if candidates is None else tuple(dict.fromkeys(map(_ref, candidates)))
        support = set()
        bindings = []
        negatives = []
        for cue in cues:
            entry = self.entries[(*ns, cue)]
            if entry.target is not None:
                t = entry.target
                bindings.append((-len(cue), -entry.bind_seq, t.kind, t.key, t))
                support.add(entry.bind_seq)
            negatives.extend(entry.negatives)
        negatives.sort(key=lambda n: n.seq)
        support.update(n.seq for n in negatives)
        rejected = tuple(dict.fromkeys(n.target for n in negatives))
        exchanges = tuple(dict.fromkeys(i for n in negatives for i in n.exchanges))
        grounded = tuple(dict.fromkeys(b[-1] for b in sorted(bindings)))
        unavailable = tuple(t for t in grounded if candidates is not None and t not in offered)
        if grounded:
            state = "SPLIT" if len(grounded) > 1 else "BOUND"
            target, alternatives = grounded[0], grounded[1:]
        elif rejected:
            state, target = "REJECTED_ONLY", None
            alternatives = tuple(t for t in offered if t not in rejected)
        else:
            state = "NONE"
            target = offered[0] if offered else None
            alternatives = offered[1:2]
        return Resolution(
            state,
            cues,
            target,
            alternatives,
            rejected,
            exchanges,
            unavailable,
            tuple(sorted(support)),
            bool(alternatives),
            self.ledger_seq,
        )


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meaning_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK(kind IN ('pick_receipt','owner_correction','advice')),
    payload TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS meaning_no_update BEFORE UPDATE ON meaning_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS meaning_no_delete BEFORE DELETE ON meaning_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
-- Another connection can disable recursive delete triggers on REPLACE.
CREATE TRIGGER IF NOT EXISTS meaning_no_replace BEFORE INSERT ON meaning_events
    WHEN EXISTS(SELECT 1 FROM meaning_events WHERE seq=NEW.seq OR event_id=NEW.event_id)
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""
# Bookmarks: same file, so the same 0600 mode and Decision 22 backup, but a
# separate table and sequence. meaning_events and older readers never see them.
_SPAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS span_advice_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS span_advice_no_update BEFORE UPDATE ON span_advice_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS span_advice_no_delete BEFORE DELETE ON span_advice_events
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS span_advice_no_replace BEFORE INSERT ON span_advice_events
    WHEN EXISTS(SELECT 1 FROM span_advice_events WHERE seq=NEW.seq OR event_id=NEW.event_id)
    BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""
_COUNT_KEYS = {"pick_receipt": "picks", "owner_correction": "corrections", "advice": "advice"}


def _decode(raw: str) -> dict:
    event = json.loads(raw)
    version = event.get("cue_norm_version")
    if type(version) is not int or version != CUE_NORM_VERSION:
        raise ValueError("unsupported cue normalization")
    return event


def _prior(db, seq: int, kind: str, speaker_id: str) -> dict:
    row = db.execute(
        "SELECT payload FROM meaning_events WHERE seq=? AND kind=?", (seq, kind)
    ).fetchone()
    if row is None:
        raise ValueError("missing reference or wrong event kind")
    prior = _decode(row[0])
    if prior["speaker_id"] != speaker_id:
        raise ValueError("cross-speaker reference")
    return prior


def _link(db, event: CorrectionEvent, payload: dict) -> None:
    if event.retracts_seq is not None:
        prior = _prior(db, event.retracts_seq, "owner_correction", event.speaker_id)
        if (prior["scope"], prior["cue_key"]) != (event.scope, payload["cue_key"]):
            raise ValueError("cross-scope or cross-cue withdrawal")
    if event.pick_seq is not None:
        pick = _prior(db, event.pick_seq, "pick_receipt", event.speaker_id)
        if pick["cue_key"] != payload["cue_key"]:
            raise ValueError("cross-cue pick reference")
        selected = TargetRef._from_record(pick["selected"])
        if selected in event.rejects:
            # Materialize the association here. Replaying corrections needs no
            # pick lookup, and restoring this target drops only its own links.
            payload["rejected_pick"] = (selected.kind, selected.key)
            payload["pick_exchanges"] = pick["exchange_ids"]


class MeaningLedger:
    def __init__(
        self, *, db_path: Path | None = None, speaker_id: str = "owner", lock_timeout_s: float = 5.0
    ):
        if (
            type(lock_timeout_s) not in (int, float)
            or not 0 <= lock_timeout_s <= threading.TIMEOUT_MAX
        ):
            raise ValueError("invalid lock timeout")
        self.lock_timeout_s = float(lock_timeout_s)
        self.speaker_id = _text(speaker_id)
        self._live = db_path is None
        if self._live:
            db_path = _live_path()
            if db_path is None:
                raise RuntimeError("an explicit isolated meaning database is required")
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.Lock()
        with self._writer(initialize=True) as db:
            db.executescript(
                f"BEGIN IMMEDIATE;\n{_SCHEMA}\n{_SPAN_SCHEMA}\n"
                f"PRAGMA user_version={SCHEMA_VERSION};\nCOMMIT;"
            )
            self._refresh(db, rebuild=True)
            self._refresh_spans(db, rebuild=True)

    def _check_live(self):
        if self._live and _live_path() != self.db_path:
            raise RuntimeError("live meaning ledger disabled")

    @contextmanager
    def _writer(self, *, initialize=False):
        # A single contention budget across threads, processes and SQLite.
        # Live startup keeps its original fail-fast behavior.
        self._check_live()
        budget = 0.0 if initialize and self._live else self.lock_timeout_s
        deadline = time.monotonic() + budget
        with ExitStack() as stack:
            if not self._lock.acquire(timeout=budget):
                raise TimeoutError("meaning writer busy")
            stack.callback(self._lock.release)
            flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
            fd = os.open(self.db_path.with_suffix(".lock"), flags, 0o600)
            stack.callback(os.close, fd)
            os.fchmod(fd, 0o600)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("meaning file lock busy") from exc
                    time.sleep(min(remaining, 0.01))
            self._check_live()
            if initialize:
                db_fd = os.open(self.db_path, flags, 0o600)
                try:
                    os.fchmod(db_fd, 0o600)
                finally:
                    os.close(db_fd)
            try:
                with closing(self._connect(timeout=max(0.0, deadline - time.monotonic()))) as db:
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if version != SCHEMA_VERSION and not (
                        initialize
                        and version == 0
                        and db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
                    ):
                        raise ValueError("unsupported meaning ledger schema")
                    yield db
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) in (
                    sqlite3.SQLITE_BUSY,
                    sqlite3.SQLITE_LOCKED,
                ):
                    raise TimeoutError("meaning database busy") from exc
                raise

    def _connect(self, *, timeout=None):
        db = sqlite3.connect(
            self.db_path,
            isolation_level=None,
            timeout=self.lock_timeout_s if timeout is None else timeout,
        )
        try:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise sqlite3.OperationalError("meaning ledger needs WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA recursive_triggers=ON")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _refresh(self, db, *, rebuild=False):
        # Copy only on a change to standing. Publish a complete view in one
        # assignment, after commit. Readers never take the writer lock.
        head = 0 if rebuild else self._head
        counts = dict.fromkeys(_COUNT_KEYS.values(), 0) if rebuild else self._counts.copy()
        entries = {} if rebuild else None
        correction_seq = 0 if rebuild else self._snapshot.ledger_seq
        for head, kind, raw in db.execute(
            "SELECT seq,kind,payload FROM meaning_events WHERE seq>? ORDER BY seq", (head,)
        ):
            counts[_COUNT_KEYS[kind]] += 1
            if kind != "owner_correction":
                continue
            event = _decode(raw)
            if entries is None:
                entries = dict(self._snapshot.entries)
            key = event["speaker_id"], event["scope"], event["cue_key"]
            current = entries.get(key, _Entry()).apply(head, event)
            if current.target is not None or current.negatives:
                entries[key] = current
            else:
                entries.pop(key, None)
            correction_seq = head
        if entries is not None:
            counts["bindings"] = sum(e.target is not None for e in entries.values())
            counts["rejected_cues"] = sum(bool(e.negatives) for e in entries.values())
            self._snapshot = MeaningSnapshot(
                self.speaker_id, correction_seq, MappingProxyType(entries)
            )
        self._head, self._counts = head, counts

    def _refresh_spans(self, db, *, rebuild=False):
        # Never raises for a bad row: an advisory bookmark must not be able to
        # stop standing from loading. Lists grow in place (no tuple copies);
        # readers take a bounded tuple slice.
        head = 0 if rebuild else self._span_head
        corrupt = 0 if rebuild else self._corrupt_spans
        seen = set() if rebuild else self._span_ids
        added, fresh = [], set()
        for head, types, event_id, raw in db.execute(
            "SELECT seq,typeof(event_id)||'/'||typeof(payload),"
            "CAST(event_id AS BLOB),CAST(payload AS BLOB)"
            " FROM span_advice_events WHERE seq>? ORDER BY seq",
            (head,),
        ):
            # Our writer stores TEXT only, and one decoded id is one bookmark:
            # the first valid row wins, any later row with its id is foreign.
            event = _span_from_row(event_id, raw) if types == "text/text" else None
            if event is None or event.event_id in seen or event.event_id in fresh:
                corrupt += 1
                continue
            fresh.add(event.event_id)
            if event.speaker_id == self.speaker_id:
                added.append(event)
        # Publish only after the whole read succeeded, so a failed read can
        # never leave half-applied appends to be repeated next time.
        spans = {} if rebuild else self._spans
        for event in added:
            spans.setdefault((event.surface, event.chat_id), []).append(event)
        seen.update(fresh)
        self._spans, self._span_head, self._corrupt_spans = spans, head, corrupt
        self._span_ids = seen

    def _record(self, kind, event) -> int:
        _text(event.event_id)
        _text(event.speaker_id)
        _scope(event.scope)
        payload = asdict(event)
        payload["cue_key"] = cue_key(event.cue)
        payload["cue_norm_version"] = CUE_NORM_VERSION
        if kind == "advice":
            payload["evidential_weight"] = 0.0
        with self._writer() as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                self._check_live()
                if kind == "owner_correction":
                    _link(db, event, payload)
                try:
                    encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
                except TypeError as exc:
                    raise ValueError("non-JSON event payload") from exc
                row = db.execute(
                    "SELECT seq,kind,payload FROM meaning_events WHERE event_id=?",
                    (event.event_id,),
                ).fetchone()
                if row is None:
                    if db.execute(
                        "SELECT 1 FROM span_advice_events WHERE event_id IN (?,CAST(? AS BLOB))",
                        (event.event_id, event.event_id),
                    ).fetchone():
                        raise ValueError("event_id already used by span_advice")
                    seq = db.execute(
                        "INSERT INTO meaning_events(event_id,kind,payload,recorded_at) VALUES(?,?,?,?)",
                        (event.event_id, kind, encoded, time.time()),
                    ).lastrowid
                elif row[1:] == (kind, encoded):
                    seq = row[0]
                else:
                    raise ValueError("conflicting replay of event_id")
            self._refresh(db)
            return seq

    def record_pick(self, receipt: PickReceipt) -> int:
        if type(receipt) is not PickReceipt:
            raise ValueError("expected PickReceipt")
        _write_ref(receipt.selected)
        _items(receipt.alternatives, _write_ref)
        _items(receipt.delivered_ids, _text)
        _items(receipt.exchange_ids, _text)
        if receipt.reply_digest != "":
            _text(receipt.reply_digest)
        if type(receipt.advice) is not tuple or any(type(a) is not dict for a in receipt.advice):
            raise ValueError("expected a tuple of advice objects")
        for item in receipt.advice:
            _zero_weight(item.get("evidential_weight", 0.0))
        return self._record("pick_receipt", receipt)

    def record_correction(self, event: CorrectionEvent, *, owner_authenticated: bool) -> int:
        if owner_authenticated is not True:
            raise PermissionError("owner authentication required")
        if type(event) is not CorrectionEvent:
            raise ValueError("expected CorrectionEvent")
        if event.speaker_id != self.speaker_id:
            raise ValueError("correction belongs to a different speaker")
        _validate_correction(event)
        return self._record("owner_correction", event)

    def record_advice(self, event: AdviceEvent) -> int:
        if type(event) is not AdviceEvent:
            raise ValueError("expected AdviceEvent")
        _zero_weight(event.evidential_weight)
        _text(event.advisor_id)
        _text(event.advice_digest)
        if event.proposed is not None:
            _write_ref(event.proposed)
        return self._record("advice", event)

    def record_span_advice(self, event: SpanAdvice) -> int:
        """Append one content-free bookmark; return its span_advice_events seq.

        Standing, ledger_seq and meaning_events are never touched.
        """
        if type(event) is not SpanAdvice:
            raise ValueError("expected SpanAdvice")
        _validate_span(event)
        if event.speaker_id != self.speaker_id:
            raise ValueError("span advice belongs to a different speaker")
        payload = asdict(event)
        payload["evidential_weight"] = 0.0
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
        with self._writer() as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                self._check_live()
                # A BLOB-stored copy of the id still occupies it.
                rows = db.execute(
                    "SELECT seq,typeof(event_id)||'/'||typeof(payload),CAST(payload AS BLOB)"
                    " FROM span_advice_events WHERE event_id IN (?,CAST(? AS BLOB)) ORDER BY seq",
                    (event.event_id, event.event_id),
                ).fetchall()
                if not rows:
                    if db.execute(
                        "SELECT 1 FROM meaning_events WHERE event_id IN (?,CAST(? AS BLOB))",
                        (event.event_id, event.event_id),
                    ).fetchone():
                        raise ValueError("event_id already used by meaning_events")
                    seq = db.execute(
                        "INSERT INTO span_advice_events(event_id,payload,recorded_at) VALUES(?,?,?)",
                        (event.event_id, encoded, time.time()),
                    ).lastrowid
                else:
                    # Idempotent only against the row replay would keep.
                    kept = next((r for r in rows if r[1] == "text/text"), None)
                    if kept is None or kept[2] != encoded.encode("utf-8"):
                        raise ValueError("conflicting replay of event_id")
                    seq = kept[0]
            self._refresh_spans(db)
            return seq

    def span_advices(
        self, *, speaker_id: str, surface: str, chat_id: str, limit: int = 8,
        answering: Collection[str] | None = None,
    ) -> tuple[SpanAdvice, ...]:
        """This speaker's bookmarks in one surface and chat, newest first.

        ``answering`` keeps only whole-turn corrections of those exchanges. It
        applies before ``limit``, so unrelated rows cannot hide the right one.
        """
        self._check_live()
        key = _text(surface), _text(chat_id)
        if type(limit) is not int or limit < 0:
            raise ValueError("invalid limit")
        if _text(speaker_id) != self.speaker_id or limit == 0:
            return ()
        spans = self._spans.get(key, ())
        if answering is not None:
            spans = [
                e for e in spans if e.relation == "unspecified" and e.prior_exchange_id in answering
            ]
        return tuple(reversed(spans[-limit:]))

    @property
    def corrupt_span_advice_count(self) -> int:
        """Bookmark rows quarantined on replay (any speaker). Standing is unaffected."""
        self._check_live()
        return self._corrupt_spans

    def rebuild_from_ledger(self) -> int:
        """Return the meaning_events high-water sequence, including receipts and advice.

        Bookmarks are replayed too, but have their own sequence.
        """
        with self._writer() as db:
            self._refresh(db, rebuild=True)
            self._refresh_spans(db, rebuild=True)
            return self._head

    def snapshot(self) -> MeaningSnapshot:
        self._check_live()
        return self._snapshot

    def counts(self) -> dict[str, int]:
        self._check_live()
        return self._counts.copy()

    def lookup_refs(
        self, query_text, *, scope="standing", speaker_id=None
    ) -> tuple[TargetRef, ...]:
        return self.snapshot().lookup_refs(query_text, scope=scope, speaker_id=speaker_id)

    def resolve_cue(self, cue, *, scope="standing", speaker_id=None, candidates=None) -> Resolution:
        return self.snapshot().resolve_cue(
            cue, scope=scope, speaker_id=speaker_id, candidates=candidates
        )

    def resolve(
        self, query_text, candidates=None, *, scope="standing", speaker_id=None
    ) -> Resolution:
        """Aggregate across cues. For multi-cue attribution, hold one snapshot
        and call its resolve_cue() for each matched cue.
        """
        return self.snapshot().resolve(query_text, candidates, scope=scope, speaker_id=speaker_id)


_LIVE: MeaningLedger | None = None
_LIVE_LOCK = threading.Lock()


def get_live_meaning_ledger() -> MeaningLedger | None:
    global _LIVE
    with _LIVE_LOCK:
        path = _live_path()
        if path is None:
            return None
        if _LIVE is None or _LIVE.db_path != path:
            _LIVE = MeaningLedger()
        return _LIVE
