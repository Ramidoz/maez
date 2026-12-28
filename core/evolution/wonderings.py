# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
wonderings.py — Maez's exploratory-mind state.

A wondering is an open question Maez is sitting with. The daemon picks
one per cycle (at most) and advances it with a single shell probe,
landing a learning that must be tied to real command output.

Invariant: no learning can exist in this store that isn't anchored to
a probe's stdout/stderr. See `validate_learning` for the enforcement
boundary. "(synthesis blocked — no concrete evidence tie)" is the
explicit stand-in when validation fails — it tells the reader that
Maez tried, couldn't ground, and did not fabricate.

Schema mirrors dream_state.py conventions (sqlite + RLock). Location
from core.paths.wonderings_db().
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

from core import paths
from core.infra.env_flags import strict_env_flag
from core.ledger.taint_stamping import ALLOWED_TAINT_LABELS, TAINT_LABEL_ORDER

logger = logging.getLogger("maez.wonderings")


def outcome_integrity_enabled() -> bool:
    """Keep probe settlement and its drive projection on the same opt-in."""
    return strict_env_flag("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED")


# Fabrication-verb denylist — same phrases the SOUL admin-fabrication
# rule enumerates. A learning containing any of these is rejected.
_FABRICATION_VERBS = (
    r"i['’]ve\s+noted",
    r"i['’]ve\s+recorded",
    r"i['’]ve\s+registered",
    r"i['’]ve\s+updated",
    r"i['’]ve\s+saved",
    r"i['’]ve\s+appended",
    r"has\s+been\s+updated",
    r"has\s+been\s+recorded",
    r"has\s+been\s+saved",
    r"\bmanifest\b",          # the specific concept Maez kept inventing
)
_FABRICATION_RE = re.compile(
    "|".join(_FABRICATION_VERBS), re.IGNORECASE,
)

# Stop words — don't count as evidence overlap. Small list; leans
# toward false-accepts rather than false-rejects since the SOUL rules
# are the real fabrication gate, this is a cheap sanity check.
_STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "then", "of", "to",
    "in", "on", "at", "for", "with", "by", "from", "as", "is", "are",
    "was", "were", "be", "been", "being", "it", "this", "that", "these",
    "those", "i", "you", "he", "she", "we", "they", "them", "my", "your",
    "our", "their", "its", "no", "not", "yes", "do", "does", "did",
    "have", "has", "had", "will", "would", "can", "could", "should",
    "may", "might", "so", "because", "which", "who", "what", "when",
    "where", "how", "why", "while", "until", "against", "into", "out",
    "up", "down", "above", "below", "over", "under", "also", "than",
    "now", "just", "very", "only", "one", "two", "three",
    # common shell / log words that don't count as evidence
    "command", "output", "stdout", "stderr", "exit", "code",
})

# Sentinel learning strings (never synthesized — we write them by rule).
#
# Two failure modes for synthesis, kept distinct so telemetry can
# separate benign starvation from real fabrication attempts:
#
#   LEARNING_SYNTH_TIMEOUT  — we never ran the synthesis LLM call because
#                             the cycle budget was exhausted. No drift
#                             signal; just the primary-first invariant
#                             working.
#   LEARNING_SYNTH_BLOCKED  — we ran synthesis and validate_learning()
#                             rejected the result. This IS the drift
#                             signal: the LLM tried to assert something
#                             that doesn't appear in the real output.
LEARNING_NO_OUTPUT = "probe returned no output"
LEARNING_MODEL_UNAVAILABLE = "(model call unavailable — no decision)"
LEARNING_NO_EXIT = "(no confirmed process exit)"
LEARNING_SYNTH_BLOCKED = "(synthesis blocked — no concrete evidence tie)"
LEARNING_SYNTH_TIMEOUT = "(synthesis skipped — no time left this cycle)"

# Deferrals-to-block threshold
DEFERRAL_BLOCK_THRESHOLD = 2
DIGESTION_WONDERING_SOURCE = "digestion"

# Constitutional quarantine from the consolidation-spine G2 amendment
# (docs/superpowers/specs/2026-07-08-consolidation-spine-v0-design.md):
# digestion-sourced wonderings cannot enter pick_next/pursuit until a
# witnessed self-formation slice deliberately lifts this.
_QUARANTINED_SOURCES = frozenset((DIGESTION_WONDERING_SOURCE,))
_QUARANTINED_SOURCE = next(iter(_QUARANTINED_SOURCES))


class WonderingCitationIntegrityError(ValueError):
    """Raised when digestion-sourced wonderings are missing citation sidecars."""

    def __init__(self, wondering_ids: list[int]):
        self.wondering_ids = wondering_ids
        super().__init__(
            "digestion wonderings missing citation sidecars: "
            f"{wondering_ids!r}"
        )


# ── helpers: evidence validation + excerpt ────────────────────────────
def stdout_excerpt(stdout: str, limit: int = 200) -> str:
    """Verbatim first N chars of stdout. Never reformatted, stored for
    audit. A reader can always check a learning against this."""
    if not stdout:
        return ""
    return stdout[:limit]


def _tokens(text: str) -> set[str]:
    """Tokenize into meaningful non-stop words for overlap checking.
    Lowercased, alphanumeric+underscore runs only, min-length 2."""
    if not text:
        return set()
    raw = re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())
    return {t for t in raw if t not in _STOP_WORDS}


def _canonical_taint_labels(labels: Iterable[str]) -> tuple[str, ...]:
    """Validate S1 taint labels and return them in S1 canonical order."""
    if labels is None:
        raise ValueError("taint_labels is required")
    if isinstance(labels, (str, bytes)):
        raise ValueError("taint_labels must be a sequence of labels")
    raw = list(labels)
    if any(not isinstance(label, str) for label in raw):
        raise ValueError("all taint labels must be strings")
    label_set = set(raw)
    if len(label_set) != len(raw):
        raise ValueError("taint_labels must not contain duplicates")
    unknown = sorted(label_set - ALLOWED_TAINT_LABELS)
    if unknown:
        raise ValueError(f"unknown taint labels {unknown!r}")
    return tuple(label for label in TAINT_LABEL_ORDER if label in label_set)


def _encode_citation_json(value) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
    except TypeError as exc:
        raise ValueError("row_citations must be JSON-serializable") from exc


def _contains_capped_citation_summary(value) -> bool:
    if isinstance(value, str):
        stripped = value.strip()
        return bool(re.search(r"(?:^|[,\s])\+(\d+|n)\b", stripped, re.IGNORECASE))
    if isinstance(value, dict):
        return any(_contains_capped_citation_summary(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_capped_citation_summary(v) for v in value)
    return False


def _validate_row_citations(row_citations) -> None:
    if not isinstance(row_citations, list) or not row_citations:
        raise ValueError("row_citations must be a non-empty list")
    if _contains_capped_citation_summary(row_citations):
        raise ValueError(
            "row_citations must be complete; capped +N summaries are forbidden"
        )
    for citation in row_citations:
        if isinstance(citation, str):
            if not citation.strip():
                raise ValueError("each row citation must name a turn_id")
            continue
        if isinstance(citation, dict):
            turn_id = citation.get("turn_id")
            if isinstance(turn_id, str) and turn_id.strip():
                continue
        raise ValueError("each row citation must name a turn_id")


def local_curiosity_citations(rows_json, labels_json) -> bool:
    """Only local, understood S1 provenance can enter a drive curiosity projection."""
    if rows_json is None and labels_json is None:
        return True  # Ordinary wonderings have no citation sidecar.

    def local(labels):
        return (isinstance(labels, list) and bool(labels)
                and set(_canonical_taint_labels(labels)) <= {"self_generated", "owner_utterance"})

    try:
        rows = json.loads(rows_json)
        _validate_row_citations(rows)
        if not local(json.loads(labels_json)):
            return False
        for row in rows:
            if isinstance(row, dict):
                if (row.keys() - {"turn_id", "chain_position", "web_tainted", "taint_labels"}
                        or ("chain_position" in row and type(row["chain_position"]) is not int)
                        or row.get("web_tainted", False) is not False
                        or ("taint_labels" in row and not local(row["taint_labels"]))):
                    return False
        return True
    except (TypeError, ValueError, RecursionError):
        return False


def validate_learning(
    learning: str,
    stdout: str,
    stderr: str,
    returncode: Optional[int],
) -> bool:
    """Return True if the learning is plausibly tied to its evidence.

    Rules, in order:
      1. Fabrication-verb denylist: reject if learning contains admin-
         fabrication phrases ("I've noted", "recorded", "manifest", etc.)
         regardless of evidence. Matches the SOUL admin-fabrication
         section; this is belt + suspenders.

      2. Empty-output case: if stdout and stderr are both effectively
         empty (and rc is 0), the ONLY accepted learning is the exact
         LEARNING_NO_OUTPUT sentinel. Anything more is invention.

      3. Token-overlap case: if there's real output, the learning must
         share at least 2 non-stopword tokens with stdout+stderr
         combined (case-insensitive, whole-token). This catches
         abstraction ("systemd is running" vs "systemd[1]: active")
         but blocks pure invention ("disk at 15%" when output said
         "RGB zones detected").
    """
    # A runner diagnostic can overlap a synthesis word for word. Reject
    # it before the caller can mirror that synthesis into lived memory.
    if outcome_integrity_enabled() and type(returncode) is not int:
        return False
    if not learning or not learning.strip():
        return False
    # Rule 1: fabrication verbs
    if _FABRICATION_RE.search(learning):
        return False
    # Rule 2: empty output
    combined = (stdout or "") + "\n" + (stderr or "")
    has_output = bool(combined.strip())
    if not has_output and returncode == 0:
        return learning.strip() == LEARNING_NO_OUTPUT
    # Rule 3: token overlap
    learn_tokens = _tokens(learning)
    evidence_tokens = _tokens(combined)
    if not learn_tokens or not evidence_tokens:
        return False
    overlap = learn_tokens & evidence_tokens
    return len(overlap) >= 2


# ── wonderings store ───────────────────────────────────────────────────
class Wonderings:
    """SQLite-backed store for open questions + their probe history."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else paths.wonderings_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(str(self.db_path))
        con.execute("PRAGMA foreign_keys = ON")
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init_schema(self):
        with self._lock, self._conn() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS wonderings (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at          REAL NOT NULL,
                    question            TEXT NOT NULL,
                    status              TEXT NOT NULL DEFAULT 'open',
                    advance_count       INTEGER NOT NULL DEFAULT 0,
                    deferral_count      INTEGER NOT NULL DEFAULT 0,
                    pending_card_id     INTEGER,
                    last_advanced       REAL,
                    source              TEXT,
                    conclusion          TEXT
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS wondering_probes (
                    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                    wondering_id            INTEGER NOT NULL
                                              REFERENCES wonderings(id),
                    created_at              REAL NOT NULL,
                    cmd                     TEXT NOT NULL,
                    stdout                  TEXT,
                    stderr                  TEXT,
                    stdout_excerpt          TEXT,
                    returncode              INTEGER,
                    learning                TEXT,
                    evidence_tied           INTEGER NOT NULL DEFAULT 0,
                    deferred                INTEGER NOT NULL DEFAULT 0,
                    pending_card_id         INTEGER,
                    resolved_from_card_at   REAL
                )
                """
            )
            # Slice 2 Session 3 — wondering-pursuit history table +
            # parent-wondering counter columns. Idempotent migration
            # safe across concurrent processes (audit B2 fix): the
            # PRAGMA-then-ALTER pattern races between two processes
            # both observing the column missing. Per-process RLock
            # doesn't cover cross-process access (daemon + CLI +
            # web surface can all hit the same DB at boot). Wrap the
            # ALTERs in try/except OperationalError so the second
            # process's "duplicate column" raise is benign.
            # Identity Spine V0 closure: a probe is an attempted action and
            # carries its own execution root, turn or no turn.
            probe_cols = {
                row[1] for row in c.execute("PRAGMA table_info(wondering_probes)").fetchall()
            }
            if "execution_root_id" not in probe_cols:
                try:
                    c.execute("ALTER TABLE wondering_probes ADD COLUMN execution_root_id TEXT")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            existing_cols = {
                row[1]
                for row in c.execute(
                    "PRAGMA table_info(wonderings)"
                ).fetchall()
            }
            if "last_pursuit_at" not in existing_cols:
                try:
                    c.execute("ALTER TABLE wonderings ADD COLUMN last_pursuit_at REAL")
                except sqlite3.OperationalError as exc:
                    # "duplicate column name" means another process
                    # raced ahead and already added it — that's the
                    # success state.
                    if "duplicate column" not in str(exc).lower():
                        raise
            if "pursuit_count" not in existing_cols:
                try:
                    c.execute(
                        "ALTER TABLE wonderings "
                        "ADD COLUMN pursuit_count INTEGER NOT NULL DEFAULT 0"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            if "bond_id" not in existing_cols:
                try:
                    c.execute(
                        "ALTER TABLE wonderings "
                        "ADD COLUMN bond_id TEXT NOT NULL DEFAULT '_LEGACY'"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            if "resolved_at" not in existing_cols:
                try:
                    c.execute("ALTER TABLE wonderings ADD COLUMN resolved_at REAL")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS wondering_pursuits (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    wondering_id      INTEGER NOT NULL
                                        REFERENCES wonderings(id),
                    decided_at        REAL NOT NULL,
                    decision          TEXT NOT NULL,
                    score             REAL,
                    components_json   TEXT
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS wondering_drive_metadata (
                    wondering_id            INTEGER PRIMARY KEY
                                                REFERENCES wonderings(id),
                    bond_id                 TEXT NOT NULL,
                    encounter_source        TEXT NOT NULL,
                    encounter_ref_digest    TEXT NOT NULL,
                    priority_class          TEXT NOT NULL,
                    salience                REAL NOT NULL,
                    autonomy_lane_hints     TEXT NOT NULL,
                    subject_kind            TEXT NOT NULL,
                    third_party_consent_allows_external_research
                                            INTEGER NOT NULL DEFAULT 0,
                    produced_via_subjective_duration_depth
                                            INTEGER NOT NULL DEFAULT 0,
                    duration_event_id       INTEGER,
                    resolution_marker_type  TEXT,
                    resolution_marker_utc   REAL,
                    transition_reason       TEXT,
                    created_at              REAL NOT NULL
                )
                """
            )
            # Preserve old digests, never infer a typed event pointer from prose.
            if "duration_event_id" not in {r[1] for r in c.execute("PRAGMA table_info(wondering_drive_metadata)")}:
                try:
                    c.execute("ALTER TABLE wondering_drive_metadata ADD COLUMN duration_event_id INTEGER")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            # D27/D37. Index the original untrusted capability receipts. Web
            # attempts never become shell probes, pursuit credit or answers.
            c.execute("""
                CREATE TABLE IF NOT EXISTS wondering_investigations (
                    id INTEGER PRIMARY KEY,
                    wondering_id INTEGER NOT NULL REFERENCES wondering_drive_metadata(wondering_id),
                    created_at REAL NOT NULL,
                    session_id TEXT NOT NULL,
                    pass_id TEXT NOT NULL,
                    execution_root_id TEXT NOT NULL UNIQUE,
                    action TEXT NOT NULL CHECK (action IN ('web_search','fetch_url')),
                    observed INTEGER NOT NULL CHECK (observed IN (0,1)),
                    target TEXT NOT NULL,
                    result_sha256 TEXT NOT NULL,
                    trust_tier TEXT NOT NULL CHECK (trust_tier = 'untrusted')
                )
            """)
            c.execute("CREATE INDEX IF NOT EXISTS ix_investigation_wid "
                      "ON wondering_investigations(wondering_id, id DESC)")
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS wondering_citations (
                    wondering_id            INTEGER PRIMARY KEY
                                                REFERENCES wonderings(id),
                    row_citations_json      TEXT NOT NULL,
                    taint_labels_json       TEXT NOT NULL,
                    receipt_id              TEXT NOT NULL
                )
                """
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS ix_wonderings_status "
                "ON wonderings (status, last_advanced)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS ix_probes_wid "
                "ON wondering_probes (wondering_id, created_at)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS ix_pursuits_wid "
                "ON wondering_pursuits (wondering_id, decided_at)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_wondering_drive_metadata_bond "
                "ON wondering_drive_metadata (bond_id)"
            )

    # ── CRUD ──────────────────────────────────────────────────────────
    def add(self, question: str, source: str = "manual", *, bond_id: str = "_LEGACY",
            supersede: tuple[int, ...] = ()) -> int:
        question = (question or "").strip()
        if not question:
            raise ValueError("question cannot be empty")
        if not isinstance(bond_id, str) or not bond_id:
            raise ValueError("bond_id must be a non-empty string")
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO wonderings (created_at, question, source, bond_id) "
                "VALUES (?, ?, ?, ?)",
                (time.time(), question, source, bond_id),
            )
            wid = cur.lastrowid
            # Preserve every old question, probe and bond. Retire the selected
            # open rows in the same transaction as their replacement.
            for old_id in supersede:
                changed = c.execute(
                    """UPDATE wonderings SET status='abandoned', conclusion=?
                       WHERE id=? AND source=? AND bond_id IN (?, '_LEGACY')
                         AND status IN ('open','active')""",
                    (f"Superseded by wondering #{wid}", old_id, source, bond_id),
                )
                if changed.rowcount != 1:
                    raise ValueError("superseded order changed before replacement")
            logger.info("wondering added #%d (source=%s): %s",
                        wid, source, question[:80])
            return wid

    def add_with_citations(
        self,
        question: str,
        *,
        source: str,
        row_citations,
        taint_labels: Iterable[str],
        receipt_id: str,
        bond_id: str = "_LEGACY",
    ) -> int:
        """Add a wondering and its citation sidecar in one transaction."""
        question = (question or "").strip()
        if not question:
            raise ValueError("question cannot be empty")
        if not isinstance(bond_id, str) or not bond_id:
            raise ValueError("bond_id must be a non-empty string")
        if not isinstance(source, str) or not source:
            raise ValueError("source must be a non-empty string")
        if not isinstance(receipt_id, str) or not receipt_id:
            raise ValueError("receipt_id must be a non-empty string")
        _validate_row_citations(row_citations)
        row_citations_json = _encode_citation_json(row_citations)
        ordered_taint_labels = _canonical_taint_labels(taint_labels)
        taint_labels_json = json.dumps(
            list(ordered_taint_labels),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO wonderings (created_at, question, source, bond_id) "
                "VALUES (?, ?, ?, ?)",
                (time.time(), question, source, bond_id),
            )
            wid = cur.lastrowid
            c.execute(
                "INSERT INTO wondering_citations "
                "(wondering_id, row_citations_json, taint_labels_json, receipt_id) "
                "VALUES (?, ?, ?, ?)",
                (wid, row_citations_json, taint_labels_json, receipt_id),
            )
            logger.info("wondering added #%d (source=%s): %s",
                        wid, source, question[:80])
            return wid

    def get(self, wondering_id: int) -> Optional[dict]:
        with self._lock, self._conn() as c:
            row = c.execute(
                "SELECT * FROM wonderings WHERE id = ?",
                (wondering_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_open(self, limit: int = 10) -> list[dict]:
        """Wonderings currently reachable for advance. Excludes
        blocked_pending_approval, resolved, abandoned."""
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT * FROM wonderings "
                "WHERE status IN ('open', 'active') "
                "  AND COALESCE(source, '') NOT IN (?) "
                "ORDER BY COALESCE(last_advanced, created_at) ASC "
                "LIMIT ?",
                (_QUARANTINED_SOURCE, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def citations_for(self, wondering_id: int) -> Optional[dict]:
        """Return decoded citation sidecar for a wondering, if present."""
        with self._lock, self._conn() as c:
            row = c.execute(
                "SELECT * FROM wondering_citations WHERE wondering_id = ?",
                (wondering_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "wondering_id": row["wondering_id"],
            "row_citations": json.loads(row["row_citations_json"]),
            "taint_labels": json.loads(row["taint_labels_json"]),
            "receipt_id": row["receipt_id"],
        }

    def assert_citation_integrity(self) -> None:
        """Fail if any digestion-sourced wondering lacks a sidecar row."""
        with self._lock, self._conn() as c:
            rows = c.execute(
                """
                SELECT w.id
                  FROM wonderings AS w
             LEFT JOIN wondering_citations AS wc
                    ON wc.wondering_id = w.id
                 WHERE w.source = 'digestion'
                   AND wc.wondering_id IS NULL
                 ORDER BY w.id ASC
                """
            ).fetchall()
        missing = [int(row["id"]) for row in rows]
        if missing:
            raise WonderingCitationIntegrityError(missing)

    def list_by_source(self, source: str) -> list[dict]:
        """All wonderings with an exact source, oldest first."""
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT * FROM wonderings WHERE source = ? "
                "ORDER BY COALESCE(last_advanced, created_at) ASC",
                (source,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_all(self, limit: int = 50) -> list[dict]:
        """All wonderings, any status, newest first. For the /wonderings
        slash command and debugging."""
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT * FROM wonderings ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_investigation(self, receipt, *, observed: bool) -> None:
        """Index a journalled receipt by its own root. Never copy a refused target."""
        with self._lock, self._conn() as c:
            c.execute("""
                INSERT INTO wondering_investigations (
                    wondering_id, created_at, session_id, pass_id, execution_root_id,
                    action, observed, target, result_sha256, trust_tier
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'untrusted')
            """, (
                receipt.ancestry["wondering_id"], time.time(), receipt.ancestry["curiosity_session_id"],
                receipt.nominating_pass_id, receipt.execution_root_id, receipt.capability,
                int(observed), receipt.query_text if observed else "", receipt.result_sha256,
            ))

    def recent_investigations(self, wondering_id: int, limit: int = 10) -> list[dict]:
        """Newest first. Join execution_root_id to the capability journal for evidence."""
        with self._lock, self._conn() as c:
            return [dict(row) for row in c.execute(
                "SELECT * FROM wondering_investigations WHERE wondering_id=? ORDER BY id DESC LIMIT ?",
                (wondering_id, max(0, int(limit))),
            )]

    def last_probe_interrupted(self, wondering_id: int) -> bool:
        """Only worker-stamped failures can retry without a new observation."""
        with self._lock, self._conn() as c:
            row = c.execute(
                """SELECT NOT evidence_tied AND learning IN (?, ?)
                     FROM wondering_probes WHERE wondering_id=? ORDER BY id DESC LIMIT 1""",
                (LEARNING_MODEL_UNAVAILABLE, LEARNING_SYNTH_TIMEOUT, wondering_id),
            ).fetchone()
            return bool(row and row[0])

    def probe_added_evidence(self, wondering_id: int, probe_id: int | None = None) -> bool:
        """Check a probe (default latest) against this question's earlier observations.

        A new attempt id or a different wording of the same result is not evidence.
        Same-command numeric jitter and column alignment changes do not
        count. Keep the original stdout and stderr for audit and learning.
        """
        def signature(text):
            return " ".join(re.sub(r"\d+(?:[.,]\d+)*", "#", text or "").split())

        with self._lock, self._conn() as c:
            c.create_function("probe_signature", 1, signature, deterministic=True)
            row = c.execute(
                """
                SELECT p.evidence_tied AND p.returncode IS NOT NULL
                       AND (trim(p.stdout) != '' OR trim(p.stderr) != '')
                       AND NOT EXISTS (
                           SELECT 1 FROM wondering_probes older
                            WHERE older.wondering_id=p.wondering_id AND older.id<p.id
                              AND older.returncode=p.returncode AND older.evidence_tied
                              AND ((older.stdout=p.stdout AND older.stderr=p.stderr)
                                   OR (older.cmd=p.cmd
                                       AND probe_signature(older.stdout)=probe_signature(p.stdout)
                                       AND probe_signature(older.stderr)=probe_signature(p.stderr)))
                       )
                  FROM wondering_probes p
                 WHERE p.wondering_id=? AND (? IS NULL OR p.id=?)
                 ORDER BY p.id DESC LIMIT 1
                """,
                (wondering_id, probe_id, probe_id),
            ).fetchone()
            return bool(row and row[0])

    def recent_probes(self, wondering_id: int, limit: int = 10) -> list[dict]:
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT * FROM wondering_probes "
                "WHERE wondering_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (wondering_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # Probe-loop awareness window: a wondering surfaced via pursuit
    # within this many seconds is deprioritised by ``pick_next`` so
    # the owner doesn't get double-touched (proactive surface PLUS
    # probe-loop card) on the same topic in adjacent cycles. Sourced
    # from the working-self ``RECENCY_HALF_LIFE_HOURS`` so the two
    # channels share a coherent pacing — single source of truth
    # (audit M2 fix: the previous draft duplicated the constant in
    # two files, courting drift on tuning).
    @classmethod
    def _pursuit_probe_cooldown_seconds(cls) -> float:
        from core.evolution.wondering_pursuit import RECENCY_HALF_LIFE_HOURS

        return RECENCY_HALF_LIFE_HOURS * 3600.0

    def pick_next(self, *, eligible=None) -> Optional[dict]:
        """Fair-rotation pick: open/active, deprioritising any
        wondering surfaced via pursuit within
        ``_PURSUIT_PROBE_COOLDOWN_SECONDS``. Among non-cooled-down
        candidates, oldest ``last_advanced`` first.

        Slice-2-Session-3 awareness: if a wondering was just surfaced
        proactively, the probe-loop should let it rest for a window
        before advancing it again. Without this, the same wondering
        can be surfaced AND have a probe card queued in adjacent
        reasoning cycles — both produce owner-visible touchpoints,
        and the doubling is intrusive."""
        with self._lock, self._conn() as c:
            cooldown_threshold = time.time() - self._pursuit_probe_cooldown_seconds()
            # Walk past parked work without starving unrelated questions.
            # Cooled rows remain the last resort, oldest pursuit first.
            rows = c.execute(
                """
                SELECT * FROM wonderings
                 WHERE status IN ('open', 'active') AND COALESCE(source, '') != ?
                 ORDER BY CASE WHEN last_pursuit_at >= ? THEN 1 ELSE 0 END,
                          CASE WHEN last_pursuit_at >= ? THEN last_pursuit_at
                               ELSE COALESCE(last_advanced, created_at) END, id
                """,
                (_QUARANTINED_SOURCE, cooldown_threshold, cooldown_threshold),
            )
            for row in rows:
                candidate = dict(row)
                if eligible is None or eligible(self, candidate):
                    return candidate
            return None

    # ── pursuit history (Slice 2 Session 3) ──────────────────────────

    def record_pursuit(
        self,
        wondering_id: int,
        *,
        decision: str,
        score: float = 0.0,
        components: Optional[dict] = None,
    ) -> Optional[int]:
        """Record a single pursuit decision against ``wondering_id``.

        ``decision`` is one of ``"surface"`` / ``"hold"`` / ``"errored"``
        (matching the trace tri-state). All three write a history row;
        only ``surface`` updates the parent wondering's
        ``last_pursuit_at`` and ``pursuit_count`` columns — those
        fields track *successful surfacings* for probe-loop
        deprioritisation, not all evaluations.

        Skips silently when ``wondering_id`` doesn't exist (defensive
        — a stale id from the daemon must not raise into the reply
        path). Returns the new history-row id on success, else None.
        """
        import json as _json

        with self._lock, self._conn() as c:
            # Defensive: confirm the parent exists. Skip silently
            # otherwise — better than a foreign-key crash.
            row = c.execute(
                "SELECT id FROM wonderings WHERE id = ?",
                (wondering_id,),
            ).fetchone()
            if row is None:
                # Stale id from the daemon — could be a real bug
                # (concurrent resolve / abandon, wrong DB path).
                # Warn but don't raise into the reply path
                # (audit M3 fix).
                logger.warning(
                    "record_pursuit skipped — wondering #%d not found",
                    wondering_id,
                )
                return None
            comps_json = (
                _json.dumps(dict(components)) if components else None
            )
            cur = c.execute(
                "INSERT INTO wondering_pursuits "
                "(wondering_id, decided_at, decision, score, components_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    wondering_id,
                    time.time(),
                    str(decision),
                    float(score),
                    comps_json,
                ),
            )
            history_id = cur.lastrowid
            if str(decision) == "surface":
                c.execute(
                    "UPDATE wonderings "
                    "SET last_pursuit_at = ?, pursuit_count = pursuit_count + 1 "
                    "WHERE id = ?",
                    (time.time(), wondering_id),
                )
            return history_id

    def recent_pursuits(
        self,
        wondering_id: int,
        limit: int = 20,
    ) -> list[dict]:
        """Return the most recent pursuit-decision rows for the given
        wondering, newest-first. Each row carries
        ``components`` (decoded from JSON; an empty dict on failure).
        """
        import json as _json

        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT * FROM wondering_pursuits "
                "WHERE wondering_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (wondering_id, limit),
            ).fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            comps_raw = d.pop("components_json", None) or "{}"
            try:
                d["components"] = _json.loads(comps_raw)
            except _json.JSONDecodeError:
                logger.warning(
                    "malformed components_json on pursuit row #%d",
                    d.get("id"),
                )
                d["components"] = {}
            out.append(d)
        return out

    def record_probe(
        self,
        wondering_id: int,
        cmd: str,
        stdout: str,
        stderr: str,
        rc: Optional[int],
        learning: str,
        evidence_tied: bool,
        deferred: bool = False,
        pending_card_id: Optional[int] = None,
        execution_root_id: Optional[str] = None,
    ) -> int:
        """Persist a probe + its learning. Updates wondering state per
        the deferred/tied flags. Does NOT call validate_learning itself —
        the caller is responsible for that (so the caller can choose the
        synthesis-blocked sentinel). With outcome integrity enabled, a
        missing process exit can only supply a diagnostic."""
        incomplete = not deferred and outcome_integrity_enabled() and type(rc) is not int
        if incomplete:
            rc, learning, evidence_tied = None, LEARNING_NO_EXIT, False
        with self._lock, self._conn() as c:
            cur = c.execute(
                """
                INSERT INTO wondering_probes
                  (wondering_id, created_at, cmd, stdout, stderr,
                   stdout_excerpt, returncode, learning,
                   evidence_tied, deferred, pending_card_id,
                   execution_root_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wondering_id, time.time(), cmd,
                    stdout, stderr,
                    stdout_excerpt(stdout), rc,
                    learning,
                    1 if evidence_tied else 0,
                    1 if deferred else 0,
                    pending_card_id,
                    execution_root_id,
                ),
            )
            probe_id = cur.lastrowid

            # Update the wondering itself
            if deferred and learning == LEARNING_MODEL_UNAVAILABLE:
                # No proposed action or refusal. Rotate without bringing
                # the order any closer to the approval blocking threshold.
                c.execute("UPDATE wonderings SET last_advanced=? WHERE id=?", (time.time(), wondering_id))
            elif deferred:
                # Increment deferral_count. Caller will call mark_blocked
                # after if threshold is exceeded.
                c.execute(
                    "UPDATE wonderings "
                    "SET deferral_count = deferral_count + 1, "
                    "    last_advanced = ? "
                    "WHERE id = ?",
                    (time.time(), wondering_id),
                )
            elif incomplete:
                # As with deferrals, rotate past this attempt without
                # crediting a completed probe or clearing earlier deferrals.
                c.execute(
                    "UPDATE wonderings SET last_advanced = ? WHERE id = ? "
                    "AND status IN ('open', 'active')",
                    (time.time(), wondering_id),
                )
            else:
                # Real probe ran — reset deferral streak, bump advance.
                c.execute(
                    "UPDATE wonderings "
                    "SET advance_count = advance_count + 1, "
                    "    deferral_count = 0, "
                    "    last_advanced = ?, "
                    "    status = CASE WHEN status = 'open' THEN 'active' "
                    "                  ELSE status END "
                    "WHERE id = ?",
                    (time.time(), wondering_id),
                )
            return probe_id

    def mark_blocked(self, wondering_id: int, pending_card_id: int):
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE wonderings "
                "SET status = 'blocked_pending_approval', "
                "    pending_card_id = ? "
                "WHERE id = ?",
                (pending_card_id, wondering_id),
            )
            logger.info("wondering #%d → blocked_pending_approval "
                        "(card %d)", wondering_id, pending_card_id)

    @staticmethod
    def _pending_probe(
        c: sqlite3.Connection, wondering_id: int, execution_root_id: str | None,
    ) -> sqlite3.Row | None:
        """Match exactly one unfilled card attempt, including across store instances."""
        if not isinstance(execution_root_id, str) or not execution_root_id.strip():
            return None
        # Reserve the write before reading. An instance lock alone cannot stop
        # two connections crediting the same root or racing a terminal change.
        c.execute("BEGIN IMMEDIATE")
        rows = c.execute(
            """
            SELECT id, wondering_id, pending_card_id,
                   (deferred = 1 AND resolved_from_card_at IS NULL
                    AND returncode IS NULL AND evidence_tied = 0
                    AND COALESCE(stdout, '') = '' AND COALESCE(stderr, '') = '') AS empty
              FROM wondering_probes WHERE execution_root_id = ? LIMIT 2
            """,
            (execution_root_id,),
        ).fetchall()
        # A refused probe is also deferred but already has an outcome.
        if len(rows) == 1 and rows[0]["wondering_id"] == wondering_id and rows[0]["empty"]:
            return rows[0]
        return None

    def unblock_from_card(
        self,
        wondering_id: int,
        stdout: str,
        stderr: str,
        rc: Optional[int],
        learning: str,
        evidence_tied: bool,
        *,
        execution_root_id: Optional[str],
    ):
        """Called when a pending card attached to this wondering has
        been APPROVED and its command executed. Fills in the real
        probe result on the deferred probe that carries the card's
        execution root, and returns the wondering to active state.

        R5: the probe row and its card share one lineage root, so the
        result goes to exactly that row. With no root, or no deferred row
        holding it, no probe row is filled: the result is never written
        onto another attempt's row (a wondering usually has two deferred
        card probes before it blocks).

        With outcome integrity enabled, only a unique, unsettled card probe
        can advance the parent, and only on a real process exit. An exit
        records a completed probe, not the correctness of an answer.
        """
        with self._lock, self._conn() as c:
            guarded = outcome_integrity_enabled()
            row = None
            if guarded:
                row = self._pending_probe(c, wondering_id, execution_root_id)
                if row is None:
                    return
                if type(rc) is not int:
                    # R2: a dispatch refusal and an interrupted execution
                    # both lack a code. Preserve the raw diagnostic only.
                    rc, learning, evidence_tied = None, LEARNING_NO_EXIT, False
            elif execution_root_id:
                row = c.execute(
                    "SELECT id FROM wondering_probes "
                    "WHERE wondering_id = ? AND deferred = 1 "
                    "AND execution_root_id = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (wondering_id, execution_root_id),
                ).fetchone()
            if row is None:
                logger.warning("wondering #%d: no deferred probe holds root %s; "
                               "card result not written to any probe row",
                               wondering_id, execution_root_id)
            if row:
                c.execute(
                    """
                    UPDATE wondering_probes
                       SET stdout = ?,
                           stderr = ?,
                           stdout_excerpt = ?,
                           returncode = ?,
                           learning = ?,
                           evidence_tied = ?,
                           deferred = 0,
                           resolved_from_card_at = ?
                     WHERE id = ?
                    """,
                    (
                        stdout, stderr, stdout_excerpt(stdout), rc,
                        learning, 1 if evidence_tied else 0,
                        time.time(), row["id"],
                    ),
                )
            if guarded:
                # A late result still belongs in history. It cannot reopen a
                # closed question, or clear a newer attempt's deferral streak.
                parent = c.execute(
                    "SELECT status, pending_card_id, "
                    "EXISTS(SELECT 1 FROM wondering_probes WHERE wondering_id = ? AND id > ?) AS newer "
                    "FROM wonderings WHERE id = ?",
                    (wondering_id, row["id"], wondering_id),
                ).fetchone()
                if parent["status"] not in ("open", "active", "blocked_pending_approval"):
                    return
                # Older rows and string request IDs can lack a numeric card
                # link. The shared root remains decisive unless IDs conflict.
                if parent["newer"] or (
                    parent["pending_card_id"] not in (None, 0)
                    and row["pending_card_id"] not in (None, 0)
                    and parent["pending_card_id"] != row["pending_card_id"]
                ):
                    if rc is not None:
                        c.execute(
                            "UPDATE wonderings SET advance_count = advance_count + 1 WHERE id = ?",
                            (wondering_id,),
                        )
                    return
                if rc is None:
                    # Release only this finished card. No advancement, no
                    # new recency signal, and no reset of the deferral streak.
                    c.execute(
                        "UPDATE wonderings SET pending_card_id = NULL, "
                        "status = CASE WHEN advance_count > 0 THEN 'active' ELSE 'open' END "
                        "WHERE id = ? AND status = 'blocked_pending_approval'",
                        (wondering_id,),
                    )
                    return
            # Return wondering to active, reset deferral streak, tick advance
            c.execute(
                """
                UPDATE wonderings
                   SET status = 'active',
                       pending_card_id = NULL,
                       deferral_count = 0,
                       advance_count = advance_count + 1,
                       last_advanced = ?
                 WHERE id = ?
                """,
                (time.time(), wondering_id),
            )
            logger.info("wondering #%d unblocked from card, learning "
                        "evidence_tied=%s", wondering_id, evidence_tied)

    def resolve(self, wondering_id: int, conclusion: str, *, resolved_at: float | None = None):
        if resolved_at is None:
            resolved_at = time.time()
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE wonderings "
                "SET status = 'resolved', conclusion = ?, resolved_at = ? "
                "WHERE id = ?",
                (conclusion.strip(), resolved_at, wondering_id),
            )
            logger.info("wondering #%d resolved: %s",
                        wondering_id, conclusion[:80])

    def abandon(self, wondering_id: int, reason: str):
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE wonderings "
                "SET status = 'abandoned', conclusion = ? "
                "WHERE id = ?",
                (reason.strip(), wondering_id),
            )
            logger.info("wondering #%d abandoned: %s",
                        wondering_id, reason[:80])

    def stats(self, window_seconds: int = 3600) -> dict:
        """Bucket recent probes by outcome. Makes evidence-tied drift and
        budget starvation visible without DB spelunking.

        Returns:
          {
            "window_seconds": int,
            "probes": total probe rows in window,
            "tied":     evidence-tied real probes,
            "invalidated": rows with learning == LEARNING_SYNTH_BLOCKED
                           (LLM tried, validate_learning rejected),
            "timeout":  rows with learning == LEARNING_SYNTH_TIMEOUT
                        (no synth call made — cycle budget),
            "deferred": rows with deferred=1 (queued to approval card),
            "no_output": rows with learning == LEARNING_NO_OUTPUT,
          }

        Invalidated is the signal to watch: a non-zero sustained rate
        means Maez is still attempting to fabricate. Timeout is benign.
        """
        cutoff = time.time() - max(1, int(window_seconds))
        with self._lock, self._conn() as c:
            rows = c.execute(
                "SELECT learning, deferred, evidence_tied "
                "FROM wondering_probes WHERE created_at >= ?",
                (cutoff,),
            ).fetchall()
        out = {
            "window_seconds": int(window_seconds),
            "probes": len(rows),
            "tied": 0,
            "invalidated": 0,
            "timeout": 0,
            "deferred": 0,
            "no_output": 0,
        }
        for r in rows:
            learning = (r["learning"] or "").strip()
            deferred = bool(r["deferred"])
            if deferred:
                out["deferred"] += 1
            if r["evidence_tied"]:
                out["tied"] += 1
            # invalidated is the drift signal: synthesis RAN and was
            # rejected by validate_learning. Deferred rows use the same
            # sentinel as a placeholder but never ran synthesis — exclude
            # them so drift isn't confused with safety/card activity.
            if learning == LEARNING_SYNTH_BLOCKED and not deferred:
                out["invalidated"] += 1
            elif learning == LEARNING_SYNTH_TIMEOUT:
                out["timeout"] += 1
            elif learning == LEARNING_NO_OUTPUT:
                out["no_output"] += 1
        return out

    def should_block(self, wondering_id: int) -> bool:
        """True if this wondering has hit the consecutive-deferral threshold
        and should be moved to blocked_pending_approval."""
        w = self.get(wondering_id)
        if not w:
            return False
        return w.get("deferral_count", 0) >= DEFERRAL_BLOCK_THRESHOLD


# ── module-level singleton for easy use from the daemon / CLI ──────────
_store: Optional[Wonderings] = None
_store_lock = threading.Lock()


def get_store() -> Wonderings:
    """Process-wide singleton. Callers don't need to instantiate."""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = Wonderings()
    return _store
