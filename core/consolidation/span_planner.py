# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Dormant consolidation-spine runtime for PHASE B2.

The runtime is callable-only. It is double-gated, lazily creates stores only
after the gates and idle predicate allow a run, emits content-light receipts
from committed re-reads, and writes only shadow artifacts in v0.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from core.consolidation import citation_lock, digester, selector, skeleton
from core.infra import paths as maez_paths
from core.infra.env_flags import strict_env_flag
from core.ledger import span_reader
from core.ledger.taint_stamping import TAINT_LABEL_ORDER
from core.ledger.writes_flag import ledger_writes_enabled
from core.memory import birth_phase

RECEIPTS_FILENAME = "consolidation_receipts.jsonl"
SPINE_DB_RELATIVE_PATH = Path("memory") / "consolidation" / "spine.sqlite3"
EPISODE_DIGESTS_DB_RELATIVE_PATH = (
    Path("memory") / "consolidation" / "episode_digests.sqlite3"
)
OUTCOME_COMMITTED = "committed"
OUTCOME_DEFERRED_SAME_SPAN = "deferred_same_span"
OUTCOME_DEAD_LETTER_SKELETON_ONLY = "dead_letter_skeleton_only"
_LOCK_REFUSAL_CODES = frozenset(citation_lock.REFUSAL_CODES)


@dataclass(frozen=True)
class ConsolidationPaths:
    ledger_db_path: Path
    spine_db_path: Path
    episode_digests_db_path: Path
    receipts_path: Path
    live_wonderings_db_path: Path | None = None


@dataclass(frozen=True)
class CommittedArtifact:
    receipt_id: str
    span_id: str
    episode_key: str
    digest_id: int
    start_chain_position: int
    end_chain_position: int
    row_count: int
    wondering_candidate_count: int
    outcome: str = OUTCOME_COMMITTED
    refusal_code: str = ""
    attempt_count: int = 1


@dataclass(frozen=True)
class ConsolidationPassResult:
    status: str
    span_id: str = ""
    after_chain_position: int = -1
    high_water: int = -1
    row_count: int = 0
    artifacts_committed: int = 0
    refusals: tuple[dict[str, Any], ...] = ()


class ArtifactVerificationError(RuntimeError):
    """No progress may be inferred from the failed read or write."""

    def __init__(self, refusal_code: str):
        self.refusal_code = refusal_code
        super().__init__(refusal_code)


def default_paths() -> ConsolidationPaths:
    data = maez_paths.data_dir()
    return ConsolidationPaths(
        ledger_db_path=birth_phase.default_ledger_path(),
        spine_db_path=data / SPINE_DB_RELATIVE_PATH,
        episode_digests_db_path=data / EPISODE_DIGESTS_DB_RELATIVE_PATH,
        receipts_path=maez_paths.logs_dir() / RECEIPTS_FILENAME,
        live_wonderings_db_path=maez_paths.wonderings_db(),
    )


def _json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def _append_receipt(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        # Preserve a torn final line, but isolate it from the next append.
        if handle.tell():
            handle.seek(-1, 2)
            if handle.read(1) != b"\n":
                handle.write(b"\n")
        handle.write((_json(row) + "\n").encode("ascii"))


def _shadow_enabled() -> bool:
    return strict_env_flag("MAEZ_CONSOLIDATION_SHADOW")


def _runtime_enabled() -> bool:
    return ledger_writes_enabled() and _shadow_enabled()


def _idle_allows_run(
    idle_inputs: Mapping[str, Any],
    *,
    min_idle_seconds: float,
) -> bool:
    if bool(idle_inputs.get("active_until_future")):
        return False
    if idle_inputs.get("camera") == "present_fresh":
        return False
    if idle_inputs.get("activity_known") is False:
        return False
    try:
        idle_for = float(idle_inputs.get("no_interaction_secs", 0.0) or 0.0)
    except (TypeError, ValueError):
        return False
    return idle_for >= min_idle_seconds


def _resolve_idle_inputs(
    *,
    idle_inputs: Mapping[str, Any] | None,
    daemon: object | None,
) -> Mapping[str, Any] | None:
    if idle_inputs is not None:
        return dict(idle_inputs)
    if daemon is None:
        return None
    from core.sensing.idle_window import idle_window_inputs as _idle_window_inputs

    return _idle_window_inputs(daemon)


def _connect(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    uri = path.resolve().as_uri()
    conn = sqlite3.connect(uri + ("?mode=ro" if readonly else ""), uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _init_spine_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS spans (
            span_id TEXT PRIMARY KEY,
            after_chain_position INTEGER NOT NULL,
            high_water INTEGER NOT NULL,
            anchor_chain_position INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            selection_mode TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shadow_wondering_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            span_id TEXT NOT NULL,
            episode_key TEXT NOT NULL,
            candidate_index INTEGER NOT NULL,
            text TEXT NOT NULL,
            row_citations_json TEXT NOT NULL,
            taint_labels_json TEXT NOT NULL,
            receipt_id TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'shadow',
            created_at REAL NOT NULL,
            UNIQUE(span_id, episode_key, candidate_index)
        );
        CREATE TABLE IF NOT EXISTS completed_artifacts (
            receipt_id TEXT PRIMARY KEY,
            span_id TEXT NOT NULL,
            episode_key TEXT NOT NULL,
            digest_id INTEGER NOT NULL,
            start_chain_position INTEGER NOT NULL,
            end_chain_position INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            wondering_candidate_count INTEGER NOT NULL,
            artifact_sha256 TEXT NOT NULL,
            completed_at REAL NOT NULL,
            UNIQUE(span_id, episode_key)
        );
        CREATE TABLE IF NOT EXISTS episode_outcomes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            span_id TEXT NOT NULL,
            episode_key TEXT NOT NULL,
            start_chain_position INTEGER NOT NULL,
            end_chain_position INTEGER NOT NULL,
            end_chain_hash TEXT NOT NULL,
            outcome TEXT NOT NULL,
            refusal_code TEXT NOT NULL DEFAULT '',
            refusal_detail TEXT NOT NULL DEFAULT '',
            attempt_count INTEGER NOT NULL,
            selection_depth TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    # Never invent a witness for a legacy completion. Unbound markers
    # remain intact and cannot advance the verified prefix.
    if "artifact_sha256" not in {row["name"] for row in conn.execute("PRAGMA table_info(completed_artifacts)")}:
        conn.execute("ALTER TABLE completed_artifacts ADD COLUMN artifact_sha256 TEXT")
    if "end_chain_hash" not in {row["name"] for row in conn.execute("PRAGMA table_info(episode_outcomes)")}:
        conn.execute("ALTER TABLE episode_outcomes ADD COLUMN end_chain_hash TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS episode_outcomes_source "
        "ON episode_outcomes(episode_key, end_chain_hash)"
    )
    conn.commit()
    return conn


def _init_digest_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS episode_digest_shadow (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            span_id TEXT NOT NULL,
            episode_key TEXT NOT NULL,
            start_chain_position INTEGER NOT NULL,
            end_chain_position INTEGER NOT NULL,
            selection_depth TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            digest_text TEXT NOT NULL,
            row_citations_json TEXT NOT NULL,
            taint_labels_json TEXT NOT NULL,
            receipt_id TEXT NOT NULL,
            created_at REAL NOT NULL,
            UNIQUE(span_id, episode_key)
        );
        """
    )
    conn.commit()
    return conn


def _check_store_paths(paths: ConsolidationPaths) -> None:
    """Never create shadow tables or append a receipt in a source store."""
    locations: set[Path] = set()
    files: set[tuple[int, int]] = set()
    for path in (
        paths.ledger_db_path, paths.live_wonderings_db_path, paths.spine_db_path,
        paths.episode_digests_db_path, paths.receipts_path,
    ):
        if path is None:
            continue
        resolved = path.resolve()
        if resolved in locations:
            raise ArtifactVerificationError("store_path_conflict")
        locations.add(resolved)
        if resolved.exists():
            stat = resolved.stat()
            key = (stat.st_dev, stat.st_ino)
            if key in files:
                raise ArtifactVerificationError("store_path_conflict")
            files.add(key)


def _check_phase(path: Path) -> None:
    if not birth_phase.s1_enabled():
        return
    try:
        phase = birth_phase.resolve(path)
    except birth_phase.LatchBlocked as exc:
        raise ArtifactVerificationError("phase_latch_blocked") from exc
    if phase.phase == birth_phase.PHASE_UNKNOWN:
        raise ArtifactVerificationError(f"phase_unknown_{phase.reason}")
    if phase.phase != birth_phase.PHASE_LIVED:
        raise ArtifactVerificationError("birth_anchor_missing")


def _birth_anchor_chain_position(ledger_db_path: Path) -> int | None:
    if not ledger_db_path.exists():
        return None
    with closing(_connect(ledger_db_path, readonly=True)) as conn:
        row = conn.execute(
            "SELECT t.chain_position FROM turns t JOIN meta m ON m.value=t.turn_id "
            "WHERE m.key='birth_event_turn_id'"
        ).fetchone()
        return None if row is None else int(row["chain_position"])


def _verified_life(paths: ConsolidationPaths, anchor: int) -> span_reader.SpanReadResult:
    """Recheck the actual birth event and S2 chain, including at the write door."""
    _check_phase(paths.ledger_db_path)
    try:
        life = span_reader.read_span(paths.ledger_db_path, after_chain_position=anchor - 1)
    except span_reader.SpanReadError as exc:
        raise ArtifactVerificationError("citation_chain_invalid") from exc
    if (
        anchor < 1 or not life.rows
        or _birth_anchor_chain_position(paths.ledger_db_path) != anchor
        or not birth_phase._is_birth_payload(life.rows[0]["turn_kind"], life.rows[0]["raw_text"])
    ):
        raise ArtifactVerificationError("lived_status_unanchored")
    return life


def _state_value(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row["value"])


def _set_state_value(conn: sqlite3.Connection, key: str, value: int | str) -> None:
    conn.execute(
        "INSERT INTO state(key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (key, str(value), time.time()),
    )
    if _state_value(conn, key) != str(value):
        raise ArtifactVerificationError("progress_unverified")


def _record_span(
    conn: sqlite3.Connection,
    *,
    span_id: str,
    after_chain_position: int,
    high_water: int,
    anchor_chain_position: int,
    row_count: int,
    selection_mode: str,
    status: str,
) -> dict[str, Any]:
    now = time.time()
    conn.execute(
        """
        INSERT INTO spans (
            span_id, after_chain_position, high_water, anchor_chain_position,
            row_count, selection_mode, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(span_id) DO UPDATE SET
            row_count=excluded.row_count,
            selection_mode=excluded.selection_mode,
            status=excluded.status,
            updated_at=excluded.updated_at
        WHERE spans.status != 'completed'
        """,
        (
            span_id,
            after_chain_position,
            high_water,
            anchor_chain_position,
            row_count,
            selection_mode,
            status,
            now,
            now,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM spans WHERE span_id = ?", (span_id,)).fetchone()
    if row is None:
        raise ArtifactVerificationError("artifact_inconsistent")
    return dict(row)


def _span_receipt(row: Mapping[str, Any], *, event: str, status: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "receipt_id": f"consolidation-span-{uuid4().hex}",
        "event": event,
        "status": status,
        "span_id": row["span_id"],
        "after_chain_position": int(row["after_chain_position"]),
        "high_water": int(row["high_water"]),
        "anchor_chain_position": int(row["anchor_chain_position"]),
        "row_count": int(row["row_count"]),
        "selection_mode": row["selection_mode"],
        "created_at": time.time(),
    }


def _refusal_receipt(
    span_row: Mapping[str, Any],
    *,
    event: str,
    refusal_code: str,
    episode_key: str = "",
    outcome: str = OUTCOME_DEFERRED_SAME_SPAN,
    attempt_count: int = 0,
    dead_letter: bool = False,
) -> dict[str, Any]:
    receipt = _span_receipt(span_row, event=event, status="refused")
    receipt["refusal_code"] = refusal_code
    receipt["outcome"] = outcome
    if attempt_count:
        receipt["attempt_count"] = int(attempt_count)
    if dead_letter:
        receipt["dead_letter"] = True
    if episode_key:
        receipt["episode_key"] = episode_key
    return receipt


def _rows_for_episode(
    rows: Iterable[Mapping[str, Any]],
    *,
    start_chain_position: int,
    end_chain_position: int,
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in rows
        if start_chain_position <= int(row.get("chain_position", -1)) <= end_chain_position
    ]


def _ordered_taints_for_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[str, ...]:
    labels: set[str] = set()
    for row in rows:
        raw = row.get("taint_labels_json", "[]")
        try:
            parsed = json.loads(raw if isinstance(raw, str) else "[]")
        except json.JSONDecodeError:
            parsed = []
        labels.update(label for label in parsed if isinstance(label, str))
    return tuple(label for label in TAINT_LABEL_ORDER if label in labels)


def _public_lived_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    anchor_chain_position: int,
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in rows
        if row.get("privacy_access") == "public"
        and int(row.get("chain_position", -1)) >= anchor_chain_position
    ]


def _prior_attempts(
    conn: sqlite3.Connection, episode_key: str, end_hash: str,
) -> tuple[int, bool]:
    # Later arrivals can change the planned span ID without changing this
    # episode. Never borrow a lock refusal from a different episode or life.
    prior = conn.execute(
        "SELECT refusal_code FROM episode_outcomes WHERE episode_key=? "
        "AND end_chain_hash=? AND outcome=?",
        (episode_key, end_hash, OUTCOME_DEFERRED_SAME_SPAN),
    ).fetchall()
    return len(prior), any(row["refusal_code"] in _LOCK_REFUSAL_CODES for row in prior)


def _record_episode_outcome(
    conn: sqlite3.Connection,
    *,
    span_id: str,
    episode: Any,
    end_hash: str,
    outcome: str,
    attempt_count: int,
    refusal_code: str = "",
    refusal_detail: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO episode_outcomes (
            span_id, episode_key, start_chain_position, end_chain_position,
            end_chain_hash, outcome, refusal_code, refusal_detail, attempt_count,
            selection_depth, row_count, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            span_id,
            episode.episode_key,
            int(episode.start_chain_position),
            int(episode.end_chain_position),
            end_hash,
            outcome,
            refusal_code,
            refusal_detail,
            int(attempt_count),
            str(episode.selection_depth),
            int(episode.row_count),
            time.time(),
        ),
    )
    if conn.execute("SELECT changes()").fetchone()[0] != 1:
        raise ArtifactVerificationError("artifact_inconsistent")


def _skeleton_digest(
    *,
    episode: Any,
    rows: list[dict[str, Any]],
    span: Mapping[str, Any],
    ledger_db_path: Path,
    refusal_code: str = "",
    call_count: int = 0,
) -> tuple[Any, digester.DigestionResult]:
    """A12 shallow coverage and G4 dead letters both use public facts only."""
    citable_rows = _public_lived_rows(
        rows,
        anchor_chain_position=int(span["anchor_chain_position"]),
    )
    citations = tuple(
        {
            "turn_id": str(row.get("turn_id", "")),
            "chain_position": int(row.get("chain_position", -1)),
        }
        for row in citable_rows
        if str(row.get("turn_id", "")).strip()
    )
    shallow_episode = episode
    if refusal_code:
        shallow_episode = selector.EpisodeSelection(
            episode_key=episode.episode_key,
            start_chain_position=episode.start_chain_position,
            end_chain_position=episode.end_chain_position,
            turn_ids=tuple(item["turn_id"] for item in citations),
            row_count=len(citations),
            selection_depth="shallow",
        )
        text = (
            "dead-letter skeleton: "
            f"episode={episode.episode_key}; "
            f"chain_positions={episode.start_chain_position}-{episode.end_chain_position}; "
            f"citable_rows={len(citations)}; "
            f"refusal_code={refusal_code}"
        )
    else:
        facts = skeleton.build(citable_rows)
        text = _json({"row_count": facts.row_count, "turn_kind_counts": facts.turn_kind_counts})
    result = digester.DigestionResult(
        status="ok",
        episode_key=episode.episode_key,
        episode_digest=text,
        row_citations=citations,
        taint_labels=_ordered_taints_for_rows(rows),
        wondering_candidates=(),
        call_count=call_count,
    )
    verdict = citation_lock.validate(
        {
            "episode_digest": result.episode_digest,
            "row_citations": list(result.row_citations),
            "taint_labels": list(result.taint_labels),
        },
        span,
        ledger_db_path,
    )
    if verdict.ok:
        return shallow_episode, result.bind_validation()
    return shallow_episode, digester.DigestionResult(
        status="deferred",
        episode_key=episode.episode_key,
        refusal_code=verdict.refusal_code or "dead_letter_lock_refusal",
        refusal_detail=",".join(verdict.detail_codes),
        call_count=call_count,
    )


def _receipt_id_for_episode(span_id: str, episode_key: str) -> str:
    safe_episode = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in episode_key)
    return f"consolidation-{span_id}-{safe_episode}"


def _attach_digests(
    conn: sqlite3.Connection, path: Path, *, readonly: bool = False,
) -> None:
    if any(row["name"] == "digests" for row in conn.execute("PRAGMA database_list")):
        return
    if not readonly:
        _init_digest_db(path).close()
    uri = path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    conn.execute("ATTACH DATABASE ? AS digests", (uri,))


def _fresh_span_id(conn: sqlite3.Connection, after: int, high_water: int) -> str:
    # A pre-atomic writer may have left an unmarked digest or candidates.
    # Never overwrite them or accidentally adopt them into a new completion.
    base = f"span-cp{after + 1}-cp{high_water}"
    names = {row[0] for row in conn.execute(
        "SELECT DISTINCT span_id FROM shadow_wondering_candidates WHERE span_id LIKE ?",
        (base + "%",),
    )}
    if any(row["name"] == "digests" for row in conn.execute("PRAGMA database_list")):
        names.update(row[0] for row in conn.execute(
            "SELECT DISTINCT span_id FROM digests.episode_digest_shadow WHERE span_id LIKE ?",
            (base + "%",),
        ))
    name = base
    attempt = 0
    while name in names:
        attempt += 1
        name = f"{base}-retry-{attempt}"
    return name


def _parts(result: digester.DigestionResult) -> list[dict[str, Any]]:
    # Freeze exactly the bytes about to be inserted, including every candidate.
    return [
        {
            "text": part.episode_digest if part is result else part.text,
            "row_citations_json": _json(part.row_citations),
            "taint_labels_json": _json(part.taint_labels),
        }
        for part in (result, *result.wondering_candidates)
    ]


def _validate_parts(
    parts: list[dict[str, Any]], rows: list[dict], anchor: int,
) -> None:
    if any(row.get("audit_trace_label") is not None for row in rows):
        raise ArtifactVerificationError("projection_trace_row")
    span = {
        "after_chain_position": rows[0]["chain_position"] - 1,
        "high_water": rows[-1]["chain_position"],
        "anchor_chain_position": anchor,
        "rows": rows,
    }
    taints = _ordered_taints_for_rows(rows)
    for part in parts:
        text = part["text"]
        if not isinstance(text, str) or not text.strip():
            raise ArtifactVerificationError("digestion_parse_failure")
        labels = json.loads(part["taint_labels_json"])
        verdict = citation_lock.validate(
            {"text": text, "row_citations": json.loads(part["row_citations_json"]),
             "taint_labels": labels}, span, rows,
        )
        if not verdict.ok:
            raise ArtifactVerificationError(verdict.refusal_code or "citation_lock_refusal")
        # G1 extends the cited-row check to *all* episode inputs, even if
        # a model chose to cite only one of the public rows.
        if labels != list(taints):
            raise ArtifactVerificationError("taint_not_inherited")


def _binding(
    marker: CommittedArtifact, depth: str, parts: list[dict[str, Any]], end_hash: str,
) -> str:
    # The verified chain tip binds uncited inputs as well as the cited rows.
    payload = _json([asdict(marker), depth, parts, end_hash])
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _read_artifact(
    conn: sqlite3.Connection, receipt_id: str, life: span_reader.SpanReadResult,
) -> CommittedArtifact:
    """Check one completion against both stores and the verified S2 snapshot."""
    matches = conn.execute(
        """SELECT c.*, o.outcome, o.refusal_code, o.attempt_count, o.end_chain_hash,
                  o.selection_depth
           FROM completed_artifacts c JOIN episode_outcomes o
           USING (span_id, episode_key, start_chain_position, end_chain_position, row_count)
           WHERE c.receipt_id=? AND o.outcome IN (?, ?)""",
        (receipt_id, OUTCOME_COMMITTED, OUTCOME_DEAD_LETTER_SKELETON_ONLY),
    ).fetchall()
    if len(matches) != 1:
        raise ArtifactVerificationError("artifact_inconsistent")
    row = matches[0]
    marker = CommittedArtifact(**{key: row[key] for key in CommittedArtifact.__annotations__})
    anchor = life.after_chain_position + 1
    start, end = marker.start_chain_position, marker.end_chain_position
    span = conn.execute("SELECT * FROM spans WHERE span_id=?", (marker.span_id,)).fetchone()
    if (
        span is None or span["anchor_chain_position"] != anchor
        or not anchor <= span["after_chain_position"] + 1 <= start <= end <= span["high_water"] <= life.high_water
        or span["row_count"] != span["high_water"] - span["after_chain_position"]
        or span["selection_mode"] != selector.SELECTION_MODE
        or marker.span_id.split("-retry-", 1)[0] != (
            f"span-cp{span['after_chain_position'] + 1}-cp{span['high_water']}"
        )
        or marker.episode_key != f"cp{start}-cp{end}"
        or marker.receipt_id != _receipt_id_for_episode(marker.span_id, marker.episode_key)
    ):
        raise ArtifactVerificationError("artifact_inconsistent")
    digest = conn.execute(
        "SELECT *, digest_text AS text FROM digests.episode_digest_shadow WHERE id=?",
        (marker.digest_id,),
    ).fetchone()
    candidates = conn.execute(
        "SELECT * FROM shadow_wondering_candidates WHERE span_id=? AND episode_key=? "
        "ORDER BY candidate_index", (marker.span_id, marker.episode_key),
    ).fetchall()
    if (
        digest is None
        or any(digest[key] != row[key] for key in (
            "span_id", "episode_key", "receipt_id", "start_chain_position",
            "end_chain_position", "row_count",
        ))
        or digest["selection_depth"] != row["selection_depth"]
        or len(candidates) != marker.wondering_candidate_count
        or any(c["candidate_index"] != i or c["receipt_id"] != receipt_id or c["mode"] != "shadow"
               for i, c in enumerate(candidates))
    ):
        raise ArtifactVerificationError("artifact_inconsistent")
    rows = life.rows[start - anchor:end - anchor + 1]
    expected_count = len(rows)
    if marker.outcome == OUTCOME_DEAD_LETTER_SKELETON_ONLY:
        expected_count = sum(r["privacy_access"] == "public" for r in rows)
    if marker.row_count != expected_count or row["end_chain_hash"] != rows[-1]["chain_hash"]:
        raise ArtifactVerificationError("artifact_inconsistent")
    parts = [
        {key: item[key] for key in ("text", "row_citations_json", "taint_labels_json")}
        for item in (digest, *candidates)
    ]
    if row["artifact_sha256"] != _binding(marker, digest["selection_depth"], parts, rows[-1]["chain_hash"]):
        raise ArtifactVerificationError("artifact_inconsistent")
    _validate_parts(parts, rows, anchor)
    return marker


def _verified_prefix(
    conn: sqlite3.Connection, life: span_reader.SpanReadResult,
) -> tuple[CommittedArtifact, ...]:
    cursor = life.after_chain_position
    boundaries = {cursor}
    artifacts = []
    for row in conn.execute("SELECT receipt_id FROM completed_artifacts ORDER BY start_chain_position"):
        marker = _read_artifact(conn, row["receipt_id"], life)
        if marker.start_chain_position != cursor + 1:
            raise ArtifactVerificationError("progress_unverified")
        artifacts.append(marker)
        cursor = marker.end_chain_position
        boundaries.add(cursor)
    completed = conn.execute(
        "SELECT COUNT(*) FROM episode_outcomes WHERE outcome IN (?, ?)",
        (OUTCOME_COMMITTED, OUTCOME_DEAD_LETTER_SKELETON_ONLY),
    ).fetchone()[0]
    if completed != len(artifacts):
        raise ArtifactVerificationError("artifact_inconsistent")
    stored = _state_value(conn, "last_digested_chain_position")
    if stored is not None and stored not in {str(position) for position in boundaries}:
        raise ArtifactVerificationError("progress_unverified")
    return tuple(artifacts)


def read_verified_artifacts(paths: ConsolidationPaths) -> tuple[CommittedArtifact, ...]:
    """Cold read of the contiguous, cited shadow prefix. Never creates or repairs stores."""
    try:
        anchor = _birth_anchor_chain_position(paths.ledger_db_path)
        if anchor is None:
            raise ArtifactVerificationError("birth_anchor_missing")
        with closing(_connect(paths.spine_db_path, readonly=True)) as conn:
            if paths.episode_digests_db_path.exists():
                _attach_digests(conn, paths.episode_digests_db_path, readonly=True)
            conn.execute("BEGIN")
            markers = _verified_prefix(conn, _verified_life(paths, anchor))
            _ensure_receipts(conn, paths.receipts_path, markers, repair=False)
            return markers
    except (sqlite3.Error, OSError, ValueError, TypeError, IndexError) as exc:
        raise ArtifactVerificationError("artifact_inconsistent") from exc


def _commit_artifact(
    *, paths: ConsolidationPaths, spine_conn: sqlite3.Connection, span_id: str,
    episode: Any, result: digester.DigestionResult, anchor: int, planned_rows: list[dict],
    outcome: str, attempt_count: int, refusal_code: str,
) -> CommittedArtifact:
    """One rollback-journal transaction for digest, candidates, outcome and marker."""
    conn = spine_conn
    receipt_id = _receipt_id_for_episode(span_id, episode.episode_key)
    start, end = episode.start_chain_position, episode.end_chain_position
    if result.status != "ok" or result.episode_key != episode.episode_key:
        raise ArtifactVerificationError("artifact_inconsistent")
    # The dataclass is frozen but its nested citation dictionaries are not.
    # Fingerprint and insert one snapshot, never two views of caller data.
    if not _runtime_enabled():
        raise ArtifactVerificationError("consolidation_disabled")
    result = deepcopy(result)
    parts = _parts(result)
    _attach_digests(conn, paths.episode_digests_db_path)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        # SQLite's multi-file crash atomicity requires disk-backed rollback
        # journals. Refuse incompatible stores instead of changing their mode.
        for schema in ("main", "digests"):
            if conn.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] not in {
                "delete", "truncate", "persist",
            }:
                raise ArtifactVerificationError("artifact_journal_unsupported")
        if (
            _state_value(conn, "last_digested_chain_position") != str(start - 1)
            or conn.execute("SELECT 1 FROM completed_artifacts WHERE end_chain_position >= ?",
                            (start,)).fetchone()
        ):
            raise ArtifactVerificationError("progress_unverified")
        if not _runtime_enabled():
            raise ArtifactVerificationError("consolidation_disabled")
        life = _verified_life(paths, anchor)
        rows = life.rows[start - anchor:end - anchor + 1]
        if (
            not anchor <= start <= end <= life.high_water
            or [r["chain_hash"] for r in rows] != [r["chain_hash"] for r in planned_rows]
        ):
            raise ArtifactVerificationError("citation_chain_invalid")
        _validate_parts(parts, rows, anchor)
        if result.validation_sha256 != result.fingerprint():
            raise ArtifactVerificationError("artifact_inconsistent")

        shared = dict(span_id=span_id, episode_key=episode.episode_key,
                      receipt_id=receipt_id, created_at=time.time())
        inserted = conn.execute(
            """INSERT INTO digests.episode_digest_shadow (
                span_id, episode_key, start_chain_position, end_chain_position,
                selection_depth, row_count, digest_text, row_citations_json,
                taint_labels_json, receipt_id, created_at
            ) VALUES (:span_id,:episode_key,:start,:end,:depth,:n,:text,
                      :row_citations_json,:taint_labels_json,:receipt_id,:created_at)""",
            dict(shared, **parts[0], start=start, end=end,
                 depth=episode.selection_depth, n=episode.row_count),
        )
        marker = CommittedArtifact(
            receipt_id, span_id, episode.episode_key, inserted.lastrowid, start, end,
            episode.row_count, len(parts) - 1, outcome, refusal_code, attempt_count,
        )
        for index, part in enumerate(parts[1:]):
            conn.execute(
                """INSERT INTO shadow_wondering_candidates (
                    span_id, episode_key, candidate_index, text, row_citations_json,
                    taint_labels_json, receipt_id, created_at
                ) VALUES (:span_id,:episode_key,:i,:text,:row_citations_json,
                          :taint_labels_json,:receipt_id,:created_at)""",
                dict(shared, **part, i=index),
            )
        _record_episode_outcome(
            conn, span_id=span_id, episode=episode, outcome=outcome, end_hash=rows[-1]["chain_hash"],
            attempt_count=attempt_count, refusal_code=refusal_code,
        )
        conn.execute(
            """INSERT INTO completed_artifacts (
                receipt_id, span_id, episode_key, digest_id, start_chain_position,
                end_chain_position, row_count, wondering_candidate_count,
                artifact_sha256, completed_at
            ) VALUES (:receipt_id,:span_id,:episode_key,:digest_id,:start_chain_position,
                      :end_chain_position,:row_count,:wondering_candidate_count,
                      :binding,:now)""",
            dict(asdict(marker), now=time.time(),
                 binding=_binding(marker, episode.selection_depth, parts, rows[-1]["chain_hash"])),
        )
        # The previous episode or its receipt could have changed during the
        # model call. Verify the entire prefix while both inserts and silent
        # omissions (e.g. RAISE(IGNORE)) can still be rolled back. Only this
        # transaction's new receipt must wait until after commit.
        life = _verified_life(paths, anchor)
        prefix = _verified_prefix(conn, life)
        if not prefix or prefix[-1] != marker:
            raise ArtifactVerificationError("artifact_inconsistent")
        _ensure_receipts(conn, paths.receipts_path, prefix[:-1], repair=False)
    return _read_artifact(conn, receipt_id, life)


def _artifact_receipt(committed: CommittedArtifact) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "receipt_id": committed.receipt_id,
        "event": "episode_artifact_committed",
        "status": "committed",
        "span_id": committed.span_id,
        "episode_key": committed.episode_key,
        "digest_id": committed.digest_id,
        "start_chain_position": committed.start_chain_position,
        "end_chain_position": committed.end_chain_position,
        "row_count": committed.row_count,
        "wondering_candidate_count": committed.wondering_candidate_count,
        "created_at": time.time(),
    }


def _receipt_object(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ArtifactVerificationError("receipt_inconsistent")
    return row


def _ensure_receipts(
    conn: sqlite3.Connection, path: Path, markers: tuple[CommittedArtifact, ...],
    *, repair: bool = True, whole_prefix: bool = True,
) -> None:
    """A crash after commit but before receipt emission must not force re-digestion."""
    expected = {}
    for marker in markers:
        expected[marker.receipt_id] = _artifact_receipt(marker)
        if marker.outcome == OUTCOME_DEAD_LETTER_SKELETON_ONLY:
            span = conn.execute("SELECT * FROM spans WHERE span_id=?", (marker.span_id,)).fetchone()
            refusal = _refusal_receipt(
                span, event="episode_refused", refusal_code=marker.refusal_code,
                episode_key=marker.episode_key, outcome=marker.outcome,
                attempt_count=marker.attempt_count, dead_letter=True,
            )
            key = marker.receipt_id + "-refusal"
            refusal["receipt_id"] = key
            expected[key] = refusal
    seen: set[str] = set()
    if path.exists():
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line, object_pairs_hook=_receipt_object)
                except json.JSONDecodeError:
                    continue  # A torn append cannot be a receipt.
                if not isinstance(row, dict):
                    continue
                key = row.get("receipt_id")
                if not isinstance(key, str) or key not in expected:
                    if whole_prefix and row.get("event") == "episode_artifact_committed":
                        raise ArtifactVerificationError("receipt_inconsistent")
                    continue
                # Emission time is not derivable from the commit. Its type
                # still matters, as do exact integer identities (True == 1).
                stamp = row.get("created_at")
                if key in seen or type(stamp) is not float or not math.isfinite(stamp) or any(
                    type(row.get(field)) is not type(value) or row[field] != value
                    for field, value in expected[key].items()
                    if field != "created_at"
                ):
                    raise ArtifactVerificationError("receipt_inconsistent")
                seen.add(key)
    for key, receipt in expected.items():
        if key not in seen:
            if not repair:
                raise ArtifactVerificationError("receipt_inconsistent")
            _append_receipt(path, receipt)
    if repair and len(seen) < len(expected):
        _ensure_receipts(conn, path, markers, repair=False, whole_prefix=whole_prefix)


def _shadow_metrics_for_span(paths: ConsolidationPaths, span_id: str) -> dict[str, Any]:
    from core.consolidation.shadow_dashboard import build_shadow_metrics

    metrics = build_shadow_metrics(paths)
    for span_metrics in metrics.get("spans", []):
        if span_metrics.get("span_id") == span_id:
            return dict(span_metrics)
    return {}


def _window_open(window_still_open: Callable[[], bool] | None) -> bool:
    if window_still_open is None:
        return True
    return bool(window_still_open())


def _result(
    status: str,
    *,
    span_id: str = "",
    after_chain_position: int = -1,
    high_water: int = -1,
    row_count: int = 0,
    artifacts_committed: int = 0,
    refusals: Iterable[Mapping[str, Any]] = (),
) -> ConsolidationPassResult:
    return ConsolidationPassResult(
        status=status,
        span_id=span_id,
        after_chain_position=after_chain_position,
        high_water=high_water,
        row_count=row_count,
        artifacts_committed=artifacts_committed,
        refusals=tuple(
            {
                "episode_key": str(item.get("episode_key", "")),
                "refusal_code": str(item.get("refusal_code", "")),
                "outcome": str(item.get("outcome", "")),
                "attempt_count": int(item.get("attempt_count", 0) or 0),
            }
            for item in refusals
        ),
    )


def run_consolidation_pass(
    *,
    paths: ConsolidationPaths | None = None,
    idle_inputs: Mapping[str, Any] | None = None,
    daemon: object | None = None,
    llm_callable: Callable[..., Any] | None = None,
    endpoint_guard: Callable[[], Any] = digester.check_digestion_endpoint_locality,
    window_still_open: Callable[[], bool] | None = None,
    after_artifact_re_read: Callable[[CommittedArtifact], None] | None = None,
    min_idle_seconds: float = 30 * 60,
) -> ConsolidationPassResult:
    """Run one dormant shadow consolidation pass if both gates allow it."""
    if not _runtime_enabled():
        return _result("disabled")

    run_paths = paths or default_paths()
    observed_idle = _resolve_idle_inputs(idle_inputs=idle_inputs, daemon=daemon)
    if observed_idle is None or not _idle_allows_run(
        observed_idle,
        min_idle_seconds=min_idle_seconds,
    ):
        return _result("not_idle")

    try:
        _check_phase(run_paths.ledger_db_path)
        _check_store_paths(run_paths)
        anchor = _birth_anchor_chain_position(run_paths.ledger_db_path)
        if anchor is None:
            raise ArtifactVerificationError("birth_anchor_missing")
        with closing(_init_spine_db(run_paths.spine_db_path)) as conn:
            if run_paths.episode_digests_db_path.exists():
                _attach_digests(conn, run_paths.episode_digests_db_path)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                life = _verified_life(run_paths, anchor)
                markers = _verified_prefix(conn, life)
                _ensure_receipts(conn, run_paths.receipts_path, markers)
                last = markers[-1].end_chain_position if markers else anchor - 1
                _set_state_value(conn, "last_digested_chain_position", last)
            span = span_reader.SpanReadResult(
                after_chain_position=last, high_water=life.high_water,
                rows=life.rows[last - anchor + 1:],
            )
            return _digest_span(
                conn, run_paths, span, anchor, llm_callable, endpoint_guard,
                window_still_open, after_artifact_re_read,
            )
    except ArtifactVerificationError as exc:
        code = exc.refusal_code
    except (sqlite3.Error, ValueError, TypeError, IndexError):
        code = "artifact_inconsistent"
    except OSError:
        code = "receipt_write_failed"
    return _result("deferred", refusals=({"refusal_code": code},))


def _digest_span(
    conn: sqlite3.Connection, paths: ConsolidationPaths, span: span_reader.SpanReadResult,
    anchor: int, llm_callable: Callable[..., Any] | None, endpoint_guard: Callable[[], Any],
    window_still_open: Callable[[], bool] | None,
    after_artifact_re_read: Callable[[CommittedArtifact], None] | None,
) -> ConsolidationPassResult:
    span_id = _fresh_span_id(conn, span.after_chain_position, span.high_water)
    selection = selector.select(span.rows)
    bounds = dict(span_id=span_id, after_chain_position=span.after_chain_position,
                  high_water=span.high_water, row_count=len(span.rows))
    plan = dict(bounds, anchor_chain_position=anchor, selection_mode=selection.selection_mode)
    span_row = _record_span(conn, status="planned", **plan)
    _append_receipt(paths.receipts_path, _span_receipt(span_row, event="span_planned", status="planned"))
    artifacts = 0

    def finish(status: str, refusal: dict[str, Any] | None = None) -> ConsolidationPassResult:
        row = _record_span(conn, status=status, **plan)
        if refusal:
            receipt = _refusal_receipt(row, event="episode_refused", **refusal)
        else:
            receipt = _span_receipt(row, event=f"span_{status}", status=status)
            receipt["artifact_count"] = artifacts
        receipt["shadow_metrics"] = _shadow_metrics_for_span(paths, span_id)
        _append_receipt(paths.receipts_path, receipt)
        return _result(status, **bounds, artifacts_committed=artifacts,
                       refusals=(refusal,) if refusal else ())

    if not span.rows:
        return finish("empty")

    recovering_lock = False
    span_view = dict(plan, rows=span.rows)
    for episode in selection.episodes:
        if not _window_open(window_still_open):
            return finish("deferred")
        rows = _rows_for_episode(
            span.rows, start_chain_position=episode.start_chain_position,
            end_chain_position=episode.end_chain_position,
        )
        end_hash = rows[-1]["chain_hash"]
        attempts, prior_lock = _prior_attempts(conn, episode.episode_key, end_hash)
        outcome = OUTCOME_COMMITTED
        code = ""
        while True:
            attempt_count = attempts + 1
            if episode.selection_depth == "shallow":
                _, result = _skeleton_digest(
                    episode=episode, rows=rows, span=span_view, ledger_db_path=paths.ledger_db_path,
                )
            else:
                result = digester.digest_episode(
                    episode, rows=rows, span=span_view, ledger_db_path=paths.ledger_db_path,
                    llm_callable=llm_callable, endpoint_guard=endpoint_guard,
                )
            if result.status == "ok":
                code = ""
                break
            code = result.refusal_code or "digestion_refused"
            if code in _LOCK_REFUSAL_CODES and prior_lock:
                shallow, fallback = _skeleton_digest(
                    episode=episode, rows=rows, span=span_view,
                    ledger_db_path=paths.ledger_db_path, refusal_code=code,
                    call_count=result.call_count,
                )
                if fallback.status == "ok":
                    episode, result = shallow, fallback
                    outcome = OUTCOME_DEAD_LETTER_SKELETON_ONLY
                    recovering_lock = True
                    break
                code = fallback.refusal_code or code
            refusal = dict(episode_key=episode.episode_key, refusal_code=code,
                           outcome=OUTCOME_DEFERRED_SAME_SPAN, attempt_count=attempt_count)
            with conn:
                _record_episode_outcome(
                    conn, span_id=span_id, episode=episode, end_hash=end_hash,
                    outcome=OUTCOME_DEFERRED_SAME_SPAN, refusal_code=code,
                    refusal_detail=result.refusal_detail, attempt_count=attempt_count,
                )
            # A recovery pass can finish the remaining episodes in this
            # window, but G4 needs TWO actual lock failures per episode.
            if not (recovering_lock and not prior_lock and code in _LOCK_REFUSAL_CODES
                    and _window_open(window_still_open) and _runtime_enabled()):
                return finish("deferred", refusal)
            _append_receipt(paths.receipts_path, _refusal_receipt(
                span_row, event="episode_refused", **refusal,
            ))
            prior_lock = True
            attempts += 1

        try:
            committed = _commit_artifact(
                paths=paths, spine_conn=conn, span_id=span_id, episode=episode, result=result,
                anchor=anchor, planned_rows=rows, outcome=outcome, attempt_count=attempt_count,
                refusal_code=code,
            )
        except (sqlite3.Error, ArtifactVerificationError) as exc:
            code = exc.refusal_code if isinstance(exc, ArtifactVerificationError) else "artifact_write_failed"
            return finish("deferred", dict(
                episode_key=episode.episode_key, refusal_code=code,
                outcome=OUTCOME_DEFERRED_SAME_SPAN, attempt_count=attempt_count,
            ))

        with conn:
            conn.execute("BEGIN IMMEDIATE")
            _ensure_receipts(conn, paths.receipts_path, (committed,), whole_prefix=False)
        if after_artifact_re_read is not None:
            after_artifact_re_read(committed)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if _state_value(conn, "last_digested_chain_position") != str(committed.start_chain_position - 1):
                raise ArtifactVerificationError("progress_unverified")
            markers = _verified_prefix(conn, _verified_life(paths, anchor))
            if not markers or markers[-1] != committed:
                raise ArtifactVerificationError("progress_unverified")
            _ensure_receipts(conn, paths.receipts_path, markers, repair=False)
            _set_state_value(conn, "last_digested_chain_position", committed.end_chain_position)
        artifacts += 1
        if not _window_open(window_still_open):
            return finish("deferred")

    return finish("completed")
