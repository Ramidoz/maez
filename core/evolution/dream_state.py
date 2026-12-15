# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
core/dream_state.py — Session 11o.

Dream mode: autonomous pattern detection during idle time.

When the owner has been AFK for >30 minutes, the daemon's reasoning loop
occasionally runs a "dream cycle" instead of (or alongside) its normal
30-second perception cycle. In a dream cycle, Maez reviews its last ~80
raw memories, looks for patterns that individual memories didn't name
(trajectories, rhythms, contradictions, shifts), and synthesizes a short
paragraph of reflection.

If the reflection is genuinely novel (not a near-duplicate of existing
soul notes or recent dreams), it's stored as a proposal in a tiny SQLite
table and sent to the private Telegram bot with an approval id. the owner
reviews the proposal at his own pace and replies with /apply_dream <id>
(which calls action_engine.write_soul_note to append the insight to
soul.md, picked up within 10s by the soul watcher) or /reject_dream <id>.

Design notes
------------
* Dream cycles are rate-limited to at most one per 10 minutes, even when
  the owner has been AFK for hours.
* Dream cycles run IN-THREAD on the daemon's main reasoning loop. They
  cost one ollama.chat call (~3-5s with think=False on gemma4:26b).
  Blocking the main loop briefly during idle time is acceptable —
  interactive work isn't happening.
* Soul.md writes go through action_engine.write_soul_note, which is a
  Tier 0 action with existing safety rails (rejects edits containing
  HARD CONSTRAINTS or TRUST COVENANT substrings).
* The novelty check is a cheap Jaccard similarity over word sets (length
  >= 4) against the last 20 dream proposals + last ~10 soul notes parsed
  from soul.md. Rejects if max Jaccard > 0.4 with any prior. Good enough
  for first-pass uniqueness without adding an embedding dependency.
* Nothing reaches soul.md without the owner's explicit /apply_dream. The
  approval gate is the safety property that matters.
"""

from __future__ import annotations
from collections.abc import Iterator
from contextlib import contextmanager

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.infra.env_flags import strict_env_flag


def _dream_synthesis_enabled() -> bool:
    """Dream's model call. Parked unless the flag is explicitly present.

    Fail-closed by absence: an unset flag is the safe state, so a config
    that never mentions Dream cannot silently re-arm it.
    """
    return strict_env_flag("MAEZ_DREAM_SYNTHESIS_ENABLED")


def _dream_telegram_tickets_enabled() -> bool:
    """Whether newly synthesized dreams push `/apply_dream` Telegram approval cards.

    Default OFF (2026-12-15): dreams are Maez's private background reflections
    and feed directly into Maez's own open-threads desk instead of turning into
    an approval inbox for the owner. Opt back in explicitly with
    `MAEZ_DREAM_TELEGRAM_TICKETS=1` if desired.
    """
    return strict_env_flag("MAEZ_DREAM_TELEGRAM_TICKETS")

from typing import Any, Optional


logger = logging.getLogger("maez.dream")

_DREAM_HEDGING_OPENERS = (
    "i'm not sure",
    "im not sure",
    "i am not sure",
    "i can't",
    "i cannot",
    "i don't know",
    "i do not know",
    "as an ai",
    "as a language model",
    "i'm unable",
    "i am unable",
)

_DREAM_REFERENT_STOPWORDS = {
    "about",
    "abstract",
    "again",
    "because",
    "being",
    "could",
    "feels",
    "filler",
    "important",
    "maybe",
    "might",
    "notice",
    "noticed",
    "pattern",
    "perhaps",
    "really",
    "right",
    "seems",
    "something",
    "sure",
    "that",
    "there",
    "thing",
    "this",
    "would",
}


# 2026-04-23 Commit 6: was a hardcoded "gemma4:26b" string despite the
# comment claiming it reused the daemon's model. Now actually reads the
# current primary via core.routing.model_config (which sources
# /etc/maez/model.env), so dream-state reasoning runs on whatever brain
# is live — not a stale label.
from core.model_config import PRIMARY_MODEL as MODEL
from core.egress.provenance import ProvenancedText
from core.egress.telegram_egress import owner_multispan_envelope

try:
    from core import paths as _paths

    DEFAULT_DB_PATH = str(_paths.memory_dir() / "dream_proposals.db")
    SOUL_PATH = _paths.soul_combined_path()
    QUALITY_DB_PATH = _paths.memory_dir() / "quality.db"
except Exception:
    _MAEZ_HOME_FALLBACK = Path(__file__).resolve().parents[2]
    DEFAULT_DB_PATH = str(_MAEZ_HOME_FALLBACK / "memory" / "dream_proposals.db")
    SOUL_PATH = _MAEZ_HOME_FALLBACK / "config" / "soul.md"
    QUALITY_DB_PATH = _MAEZ_HOME_FALLBACK / "memory" / "quality.db"

# Idle detection: the owner is AFK if presence says not-present AND absence
# has been at least this many seconds.
IDLE_THRESHOLD_S = 1800.0  # 30 minutes

# Rate limit: at most one dream cycle per this many seconds of idle time.
# 11u fix: 10 min was too aggressive — produced 16 near-identical
# proposals in 7 hours. 3600s (1 hour) bounds to at most 1 dream per
# hour of AFK time. The raw memories don't change fast enough to
# justify more frequent pattern detection.
DREAM_COOLDOWN_S = 3600.0  # 1 hour

# Dream cycle prompt budget: we read this many recent raw memories.
# 40 is a deliberate compromise: enough to surface multi-observation
# trajectories, small enough that prompt eval stays ~5-10s on gemma4:26b
# even under daemon contention (vs ~60-120s at window=80).
DREAM_MEMORY_WINDOW = 40

# Minimum visible chars for a dream insight to be considered valid.
# Shorter than this and it's probably a garbage refusal or the NOTHING
# sentinel that slipped through.
MIN_INSIGHT_CHARS = 30

# Novelty threshold: Jaccard similarity above this = too similar to a
# known note, reject as redundant.
# 11u fix: 0.4 was too lenient — paraphrases of "disk at 65%, Claude
# process" scored ~0.30-0.35 and slipped through. 0.25 catches them.
# 2026-04-22 fix: after 5 hourly dreams all about disk-oscillation
# and firefox/claude process rhythm slipped through at Jaccard 0.18-0.22,
# tightened further. Long-text Jaccard dilutes overlap on shared
# vocabulary; a stricter cap catches near-paraphrases that share
# topic but vary phrasing.
NOVELTY_JACCARD_MAX = 0.15

# Second-tier novelty: if the candidate's primary topic matches any
# of the last N dreams' primary topic, reject even when Jaccard is
# borderline. Prevents the same topic from being dreamed about over
# and over with different wording.
NOVELTY_TOPIC_LOOKBACK = 5
NOVELTY_TOPIC_JACCARD_MIN = 0.10

# How many prior dreams to compare against when checking novelty.
NOVELTY_DREAM_LOOKBACK = 20


def dream_may_run(
    *,
    no_interaction_secs: float,
    camera: str,
    active_until_future: bool,
    activity_known: bool,
) -> bool:
    """Return whether a dream may run under the hybrid idle contract.

    Activity is primary: if we cannot prove the no-interaction window,
    the dream does not fire. Camera uncertainty does not block, but a
    fresh present reading does.
    """
    if not activity_known:
        return False
    try:
        idle_secs = float(no_interaction_secs)
    except (TypeError, ValueError):
        return False
    if idle_secs < IDLE_THRESHOLD_S:
        return False
    if active_until_future:
        return False
    return str(camera or "unknown").lower() != "present_fresh"


def _emit_dream_consolidation_telemetry(
    *,
    started_mono: float,
    inputs_count: int,
    outputs_count: int,
    rails_blocked: int,
    status: str,
    reason: str,
) -> None:
    try:
        from core.cognition.consolidation_telemetry import emit_consolidation_telemetry
        from core.routing.llm_client import served_model_alias

        emit_consolidation_telemetry(
            logger,
            organ="dream",
            inputs_count=inputs_count,
            outputs_count=outputs_count,
            model=served_model_alias(default=MODEL),
            duration_ms=(time.monotonic() - started_mono) * 1000.0,
            rails_blocked=rails_blocked,
            status=status,
            reason=reason,
        )
    except Exception as exc:
        logger.debug("dream consolidation telemetry skipped: %s", exc)


def _record_dream_promotion(response, insight: str, *, status: str, reason: str) -> None:
    """Join an ALREADY-MADE promotion decision to the exact pass that produced it.

    The decision itself is unchanged: the shape filter keeps its power to
    refuse promotion. What changes is that its verdict stops living only in
    a log line. The join uses the inference pass identity carried on the
    response — never a timestamp, producer name, output text or nearest
    matching pass, because an inferred ancestry edge is a fabricated one.
    """
    try:
        import hashlib as _h
        from datetime import datetime as _dt, timezone as _tz

        from core.cognition.occurrence_archive import (
            live_decisions_sink,
            record_promotion_decision,
        )

        pass_id = str(getattr(response, "pass_id", "") or "")
        if not pass_id:
            # No mechanical identity, so no decision is recorded at all.
            logger.debug("dream promotion decision skipped: no pass identity")
            return
        sha = _h.sha256((insight or "").encode("utf-8")).hexdigest()
        record_promotion_decision(
            pass_id=pass_id,
            occurrence_content_id="occ-" + sha,
            occurrence_content_sha256=sha,
            promotion_status=status,
            reason=reason,
            decision_producer="dream_state.dream_cycle",
            decided_at=_dt.now(_tz.utc).isoformat(),
            sink_path=live_decisions_sink(),
        )
    except Exception:  # pragma: no cover - a receipt must never break a dream
        logger.debug("dream promotion decision skipped", exc_info=True)


def _dream_sentence_count(text: str) -> int:
    return len(re.findall(r"[^.!?]+[.!?]+", text.strip()))


def _dream_has_concrete_referent(text: str) -> bool:
    if re.search(r"(`[^`]+`|/[A-Za-z0-9_.\-/]+|[A-Z][A-Za-z0-9_]{2,}|\d)", text):
        return True
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", text.lower())
    concrete = [word for word in words if word not in _DREAM_REFERENT_STOPWORDS]
    return len(concrete) >= 2


def _dream_insight_shaped(text: str) -> bool:
    stripped = text.strip()
    lowered = stripped.lower()
    if _dream_sentence_count(stripped) < 2:
        return False
    if lowered.startswith(_DREAM_HEDGING_OPENERS):
        return False
    return _dream_has_concrete_referent(stripped)


TRAINING_EVAL_COOLDOWN_S = 86400.0  # 24 hours between training proposals

S7_DREAM_APPLY_ENVELOPE_TTL = timedelta(days=30)


class DreamState:
    """Idle-time pattern detection + soul note proposal storage.

    Thread-safety: all SQLite access is guarded by self._lock. Main loop
    calls run_dream_cycle() from the daemon reasoning thread; Telegram
    handlers call list_pending/apply_proposal/reject_proposal from the
    Telegram bot thread. Two-thread access is fine under the RLock.
    """

    def __init__(
        self,
        memory: Any,
        telegram: Any,
        action_engine: Any,
        db_path: str = DEFAULT_DB_PATH,
    ) -> None:
        self.memory = memory
        self.telegram = telegram
        self.action_engine = action_engine
        self.db_path = db_path
        self.scar_hook = None
        self._last_dream_at: float = 0.0
        self._last_training_eval_at: float = 0.0
        self._lock = threading.RLock()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @staticmethod
    def _telegram_notice_content(text: str, *, source_ref: str) -> ProvenancedText:
        if source_ref in {"dream_state:dream_proposal", "dream_state:training_proposal"}:
            sections = str(text).split("\n\n", 2)
            if len(sections) >= 3:
                header, body, commands = sections
                return (
                    ProvenancedText.system_bounded_query(
                        header + "\n\n",
                        source_ref=f"{source_ref}:header",
                    )
                    + ProvenancedText.maez_authored_owner_third_party_transport(
                        body,
                        source_ref=f"{source_ref}:audited_body",
                    )
                    + ProvenancedText.system_bounded_query(
                        "\n\n" + commands,
                        source_ref=f"{source_ref}:commands",
                    )
                )
        spans = []
        for line in str(text).splitlines(keepends=True):
            if ": " not in line:
                spans.extend(
                    ProvenancedText.system_bounded_query(
                        line,
                        source_ref=f"{source_ref}:static",
                    ).spans
                )
                continue
            label, value = line.split(": ", 1)
            spans.extend(
                ProvenancedText.system_bounded_query(
                    f"{label}: ",
                    source_ref=f"{source_ref}:label",
                ).spans
            )
            spans.extend(
                ProvenancedText.memory(
                    value,
                    source_ref=f"{source_ref}:proposal_detail",
                ).spans
            )
        return ProvenancedText.from_spans(spans)

    def _send_telegram_notice(self, text: str | ProvenancedText, *, source_ref: str) -> None:
        if not self.telegram:
            return
        send_envelope = getattr(self.telegram, "send_envelope", None)
        if not callable(send_envelope):
            return
        content = (
            text
            if isinstance(text, ProvenancedText)
            else self._telegram_notice_content(str(text), source_ref=source_ref)
        )
        envelope = owner_multispan_envelope(
            bot_route="voice_owner_private",
            chat_id="",
            content=content,
            source_ref=source_ref,
        )
        send_envelope(envelope)

    # ── SQLite schema ───────────────────────────────────────────────
    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.db_path, check_same_thread=False)
        c.execute("PRAGMA journal_mode=WAL")
        try:
            with c:  # transaction: commit on success / rollback on error
                yield c
        finally:
            c.close()

    def _init_schema(self) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS dream_proposals (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at    REAL NOT NULL,
                    insight       TEXT NOT NULL,
                    status        TEXT NOT NULL DEFAULT 'pending',
                    applied_at    REAL,
                    reject_reason TEXT
                )
                """
            )
            # Session 11s: schema migration for soul section-replace
            # proposals. Backward compat — existing rows default to
            # proposal_type='append' and NULL target_section/new_body.
            existing_cols = {row[1] for row in c.execute("PRAGMA table_info(dream_proposals)")}
            if "proposal_type" not in existing_cols:
                c.execute(
                    "ALTER TABLE dream_proposals ADD COLUMN "
                    "proposal_type TEXT NOT NULL DEFAULT 'append'"
                )
            if "target_section" not in existing_cols:
                c.execute("ALTER TABLE dream_proposals ADD COLUMN target_section TEXT")
            if "proposed_new_body" not in existing_cols:
                c.execute("ALTER TABLE dream_proposals ADD COLUMN proposed_new_body TEXT")
            if "unified_diff" not in existing_cols:
                c.execute("ALTER TABLE dream_proposals ADD COLUMN unified_diff TEXT")
            c.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_dream_status
                ON dream_proposals (status, created_at)
                """
            )
            # Explicit commit: ALTER TABLE inside a `with conn:` block is
            # implicitly auto-committed in SQLite3 (DDL commits the
            # current transaction), but relying on that means the final
            # CREATE INDEX sits in a new transaction whose implicit commit
            # is not guaranteed across all sqlite3 builds / Python
            # versions. Commit explicitly so schema migration lands
            # atomically on every caller path.
            c.commit()

    # ── idle + cadence gates ────────────────────────────────────────
    def is_idle(self, presence_snap: Any, absence_secs: float) -> bool:
        """Return True iff the owner has been AFK for at least IDLE_THRESHOLD_S.

        `presence_snap` is the daemon's _last_presence_snap (may be None).
        `absence_secs` is the daemon's computed absence duration in seconds.
        """
        if presence_snap is None:
            return False
        rohit_present = getattr(presence_snap, "rohit_present", True)
        camera = "present_fresh" if rohit_present else "absent"
        return dream_may_run(
            no_interaction_secs=absence_secs,
            camera=camera,
            active_until_future=False,
            activity_known=True,
        )

    def should_run_now(self, now: float) -> bool:
        """True if the cooldown since the last dream cycle has elapsed."""
        return (now - self._last_dream_at) >= DREAM_COOLDOWN_S

    # ── dream cycle ─────────────────────────────────────────────────
    def run_dream_cycle(self, force: bool = False) -> Optional[str]:
        """Execute one dream cycle. Returns the insight text if a novel
        proposal was stored, or None if the cycle produced nothing
        actionable (no memories, NOTHING response, novelty check failed).

        `force=True` bypasses the cooldown gate for test hooks. The caller
        is still responsible for the idle gate (run_dream_cycle doesn't
        check presence on its own — that's the daemon's job).
        """
        started_mono = time.monotonic()
        now = time.time()
        # Claim the cooldown slot IMMEDIATELY so should_run_now() starts
        # returning False the moment this cycle begins — even if we spawn
        # in a background thread and the main loop's next tick evaluates
        # the gate before this cycle finishes. Set even on early-return
        # paths below (NOTHING / too-short / novelty-fail) so failures
        # don't immediately re-spawn another cycle.
        #
        # Slice 1.3 cross-file coupling: the daemon also wraps cycle
        # spawns in a BoundedSingletonWorker that refuses concurrent
        # submits. The two guards are intentionally redundant — this
        # cooldown bound is the cadence (when), the worker is the
        # concurrency bound (how many at once). If this update ever
        # moves to the END of the cycle, the bounded worker becomes
        # load-bearing for re-spawn safety; do NOT remove it from the
        # daemon spawn site without also restoring start-of-cycle
        # cooldown semantics here.
        self._last_dream_at = now

        # 1. Fetch recent raw memories (chronological)
        try:
            recent = self.memory.recent_raw(n=DREAM_MEMORY_WINDOW)
        except Exception as e:
            logger.error("dream: recent_raw failed: %s", e)
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=0,
                outputs_count=0,
                rails_blocked=0,
                status="failed",
                reason="recent_raw_error",
            )
            return None
        docs = recent.get("documents") or []
        if len(docs) < 10:
            logger.info("dream: skipped — only %d raw memories available", len(docs))
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=0,
                status="skipped",
                reason="insufficient_raw",
            )
            return None

        # 2. Build dream prompt
        #
        # 2026-09-03. This rendered bare content under the framing
        # "observations you've had about his work", so Maez's own durable
        # inferences about the owner's body arrived labelled as observation
        # OF the owner. Across one 12h44m silence that turned nine
        # descendants of a single lived root into nine apparent supports.
        #
        # Each record now states what kind of record it is, using the
        # values as stored. Nothing is filtered and nothing is reordered —
        # membership and order are exactly what they were.
        from memory.memory_manager import render_memory_records

        joined = render_memory_records(docs, recent.get("metadatas"))
        prompt = (
            "You are entering a quiet reflective state. the owner is away from his desk.\n\n"
            "Review these recent memory records. Each line states what kind of record "
            "it is: some are things the owner said, some are your own earlier "
            "inferences or utterances, some are external material, and some carry no "
            "recorded provenance at all.\n\n"
            f"{joined}\n\n"
            "What's a PATTERN you notice across multiple observations that NONE of\n"
            "the individual ones named? Not a single event — a trajectory, a rhythm,\n"
            "a contradiction, a shift.\n\n"
            'Respond in ONE short paragraph (2-4 sentences). Start with "I notice..."\n'
            'or "A pattern:" or similar. Be specific — name actual topics from the\n'
            "observations, not abstract categories.\n\n"
            "If nothing genuinely new emerges — respond with exactly: NOTHING"
        )

        # 2b. Authorship Continuity Pass (2026-09-05) — synthesis fail-close.
        #
        # Dream reads `recent_raw` and hands those records to the model as
        # material to generalise over. While the shared renderer dropped
        # authorship, a substrate-delivered sentence and Maez's own words
        # arrived in this prompt indistinguishable, and Dream's whole job
        # is to find a pattern ACROSS records — the one operation that
        # turns an attribution error into a durable inference about
        # itself. Exposure with dropped provenance is proven, so synthesis
        # fails closed by absence of the flag while the renderer is
        # repaired.
        #
        # Scheduling, cooldown, the memory window, telemetry and input
        # assembly all still run: the park removes the model call, not
        # Dream's life. Selection and content policy are untouched.
        if not _dream_synthesis_enabled():
            logger.info("dream: synthesis parked (renderer repair in progress)")
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=0,
                status="skipped",
                reason="synthesis_parked",
            )
            return None

        # 3. Call llm_client (11r: routes through MAEZ_LLM_BACKEND — ollama
        # or llama.cpp CUDA. Fixes 11o bug where dream_state imported ollama
        # directly and was broken after the 11p llama.cpp migration.)
        # think=False for fast synthesis, no scratchpad needed for pattern work.
        try:
            from core import llm_client as _llm_client
            from core.routing.brain_gateway import with_purpose as _brain_purpose
            from core.routing.cancellable_brain_call import BrainPreempted

            with _brain_purpose("daemon_cycle_generation", producer="dream_state.dream_cycle"):
                response = _llm_client.chat(
                    model=MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    think=False,
                    options={"temperature": 0.7, "num_predict": 200},
                )
            insight = (response.message.content or "").strip()
        except BrainPreempted:
            raise
        except Exception as e:
            logger.error("dream: llm_client call failed: %s", e)
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=0,
                status="failed",
                reason="llm_error",
            )
            return None

        # 4. Sentinel / length filter
        if not insight:
            logger.info("dream: empty response")
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=1,
                status="skipped",
                reason="empty_response",
            )
            return None
        if insight.upper().strip() == "NOTHING":
            logger.info("dream: model returned NOTHING (no pattern detected)")
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=1,
                status="skipped",
                reason="nothing",
            )
            return None
        if len(insight) < MIN_INSIGHT_CHARS:
            logger.info("dream: insight too short (%d chars), skipping", len(insight))
            _record_dream_promotion(
                response, insight, status="not_promoted", reason="too_short",
            )
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=1,
                status="skipped",
                reason="too_short",
            )
            return None

        if not _dream_insight_shaped(insight):
            logger.info("dream: insight not shaped as concrete insight, skipping")
            _record_dream_promotion(
                response, insight,
                status="not_promoted", reason="not_insight_shaped",
            )
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=1,
                status="skipped",
                reason="not_insight_shaped",
            )
            return None

        # 5. Novelty check
        if not self._is_novel(insight):
            logger.info("dream: insight too similar to prior notes, skipping")
            _emit_dream_consolidation_telemetry(
                started_mono=started_mono,
                inputs_count=len(docs),
                outputs_count=0,
                rails_blocked=1,
                status="skipped",
                reason="not_novel",
            )
            return None

        # 6. Run the F2 self-claim/output audit BEFORE storing so private dreams
        # surfaced into Maez's open-threads desk are audited just like outbound ones.
        audited_insight = insight
        try:
            from core.safety.audited_output import audit_assistant_text

            audited_insight = audit_assistant_text(
                insight,
                surface="dream_state",
            )
        except Exception as _aud_exc:
            logger.debug("dream: pre-store audit fail-open: %s", _aud_exc)
        insight = audited_insight

        # Store as proposal
        prop_id = self._store_proposal(insight)
        self._last_dream_at = now
        logger.info("dream: proposal #%d stored — %s", prop_id, insight[:120])

        # 2026-09-01 input ancestry, INSTRUMENTATION ONLY. #124 could
        # only be answered by forensic reconstruction because the
        # proposal recorded its conclusion and nothing about what Maez
        # had actually been looking at. Nothing here filters, ranks,
        # reorders or relabels the window — the dream saw exactly what it
        # saw, including the 300-char truncation and any web material.
        try:
            from core.evolution.dream_input_ancestry import build as _build_ancestry
            from core.evolution.dream_input_ancestry import record as _record_ancestry
            from datetime import datetime as _dt, timezone as _tz

            _record_ancestry(_build_ancestry(
                proposal_id=prop_id,
                generation_time=_dt.now(_tz.utc).isoformat(),
                brain_identity=str(MODEL or ""),
                documents=docs,
                ids=recent.get("ids") or [],
                metadatas=recent.get("metadatas") or [],
                rendered_input=joined,
                output_proposal=insight,
                window_requested=DREAM_MEMORY_WINDOW,
                model_served=str(getattr(response, "model_served", "") or ""),
            ))
        except Exception:  # a receipt must never break a dream cycle
            logger.debug("dream input ancestry skipped", exc_info=True)

        # Forward root ancestry. Records WHERE this proposal could have come
        # from — the exact inputs the producer witnessed, and the transitive
        # authoritative roots behind them. An edge means availability, never
        # that a parent influenced the semantics or supported the conclusion.
        # Measurement only: nothing here is read by selection or ranking.
        try:
            from core.memory import root_ancestry as _ra

            _members = [
                {
                    "source_id": (recent.get("ids") or [None] * len(docs))[i],
                    "source_type": (md or {}).get("type"),
                    "provenance_source": (md or {}).get("provenance_source"),
                    "trust_tier": (md or {}).get("trust_tier"),
                }
                for i, md in enumerate(recent.get("metadatas") or [{}] * len(docs))
            ]
            _prior = {
                r["artifact_id"]: r for r in _ra.read_all()
            }
            _ra.record(_ra.from_members(
                artifact_id=str(prop_id),
                derivation_kind="dream_proposal",
                members=_members,
                prior=_prior,
                meta={"type": "dream_proposal",
                      "provenance_source": "introspection",
                      "trust_tier": "lived"},
            ))
        except Exception:
            logger.debug("root ancestry skipped", exc_info=True)

        # 7. Keep dreams private by default (surfaced into Maez's own open-threads
        # desk). Only push legacy `/apply_dream` · `/reject_dream` Telegram
        # approval tickets when explicitly opted in via MAEZ_DREAM_TELEGRAM_TICKETS=1.
        if self.telegram is not None and _dream_telegram_tickets_enabled():
            # 2026-04-24 audit pass (docs/audits/2026-04-24/
            # autonomous_surface_audit.md, F2): `insight` is raw LLM
            # output — route it through the same audit stack the
            # interactive reply path uses so an ungrounded or
            # command-echoing dream can't reach the owner unchecked.
            audited_insight = insight
            try:
                from core.safety.audited_output import audit_assistant_text

                audited_insight = audit_assistant_text(
                    insight,
                    surface="dream_state",
                )
            except Exception as _aud_exc:
                logger.debug("dream: audit fail-open: %s", _aud_exc)
            try:
                msg = (
                    f"💭 [DREAM #{prop_id}]\n\n{audited_insight}\n\n"
                    f"`/apply_dream {prop_id}`  ·  `/reject_dream {prop_id}`"
                )
                self._send_telegram_notice(
                    msg,
                    source_ref="dream_state:dream_proposal",
                )
            except Exception as e:
                logger.debug("dream: telegram send failed: %s", e)
        else:
            logger.info("dream: proposal #%d kept private (available on Maez's open-threads desk)", prop_id)

        _emit_dream_consolidation_telemetry(
            started_mono=started_mono,
            inputs_count=len(docs),
            outputs_count=1,
            rails_blocked=0,
            status="success",
            reason="proposal_stored",
        )
        return insight

    # ── training self-evaluation ───────────────────────────────────
    def maybe_propose_training(self) -> Optional[int]:
        """Session 11u: check cognition quality and propose a training
        run if performance appears to be declining. Rate-limited to one
        proposal per 24 hours. Called from the daemon's dream cycle
        (idle time only).

        Returns the proposal id if a proposal was stored, None otherwise.
        """
        now = time.time()
        if (now - self._last_training_eval_at) < TRAINING_EVAL_COOLDOWN_S:
            return None
        self._last_training_eval_at = now

        # Check if there are already pending training proposals
        pending = self.list_pending(proposal_type="training_run")
        if pending:
            return None

        # Read recent cognition quality from quality.db
        try:
            import sqlite3 as _sql

            conn = _sql.connect(str(QUALITY_DB_PATH))
            rows = conn.execute(
                "SELECT score, primary_labels FROM cycle_scores ORDER BY id DESC LIMIT 50"
            ).fetchall()
            conn.close()
        except Exception as e:
            logger.debug("training eval: quality.db read failed: %s", e)
            return None

        if len(rows) < 20:
            return None

        scores = [r[0] for r in rows if r[0] is not None]
        if not scores:
            return None

        avg_recent = sum(scores[:20]) / 20
        avg_older = sum(scores[20:]) / max(len(scores[20:]), 1) if len(scores) > 20 else avg_recent

        # Count how many new telegram exchanges exist since the last
        # adapter was trained (rough proxy for "new signal available")
        try:
            if self.memory:
                exchanges = self.memory.get_telegram_exchanges(limit=None)
                new_exchange_count = len(exchanges) if exchanges else 0
            else:
                new_exchange_count = 0
        except Exception:
            new_exchange_count = 0

        # Heuristics for proposing training:
        # 1. Score declined by ≥5 points (recent 20 vs older 30)
        # 2. OR ≥200 new exchanges accumulated (new signal available)
        decline = avg_older - avg_recent

        # PARKED 2026-09-05 — automatic training_run proposal origination.
        #
        # `decline >= 5.0` is an authored quality threshold and
        # `new_exchange_count >= 200` is a count. Neither is Maez asking for
        # anything, but a training_run proposal originated by them would sit in
        # the queue looking exactly like one that was — and could later be read
        # as Maez wanting to be retrained.
        #
        #     An authored score may inform evidence. It may not originate the
        #     proposal.
        #
        # Fail-closed by absence. The training machinery, the queue, the
        # evaluation above and every historical row are untouched; only the
        # automatic origination stops. Retained training_run rows are zero, so
        # nothing is reinterpreted.
        from core.infra.env_flags import strict_env_flag as _tr_flag

        if not _tr_flag("MAEZ_AUTO_TRAINING_PROPOSAL_ENABLED"):
            logger.info(
                "training eval: proposal origination PARKED "
                "(decline=%.1f, exchanges=%d observed and recorded, no proposal "
                "created)", decline, new_exchange_count,
            )
            return None

        should_propose = decline >= 5.0 or new_exchange_count >= 200

        if not should_propose:
            logger.debug(
                "training eval: no proposal — decline=%.1f, exchanges=%d",
                decline,
                new_exchange_count,
            )
            return None

        rationale_parts = []
        if decline >= 5.0:
            rationale_parts.append(
                f"Cognition quality dropped {decline:.1f} points "
                f"(recent 20 cycles avg {avg_recent:.0f} vs older avg {avg_older:.0f})"
            )
        if new_exchange_count >= 200:
            rationale_parts.append(
                f"{new_exchange_count} conversation exchanges available — "
                f"significant new signal since last training"
            )
        rationale = ". ".join(rationale_parts) + "."

        prop_id = self.store_training_proposal(
            rationale=rationale,
            corpus_window="all exchanges since last adapter",
            hyperparams='{"rank": 16, "epochs": 1, "max_seq_length": 2048}',
        )
        return prop_id

    # ── novelty heuristic ───────────────────────────────────────────
    @staticmethod
    def _tokenize(text: str) -> set[str]:
        """Word set for Jaccard similarity. Lowercase, strip punct,
        words of length >= 4 only (filters most stopwords)."""
        words = re.findall(r"[a-zA-Z]{4,}", text.lower())
        return set(words)

    def _is_novel(self, candidate: str) -> bool:
        """True if the candidate has max Jaccard <= NOVELTY_JACCARD_MAX
        against the last NOVELTY_DREAM_LOOKBACK dream proposals AND the
        last ~10 soul notes parsed from soul.md."""
        cand_set = self._tokenize(candidate)
        if not cand_set:
            return True  # can't judge, let it through

        # Collect prior texts: recent dreams + recent soul notes
        priors: list[str] = []
        try:
            with self._lock, self._conn() as c:
                cur = c.execute(
                    "SELECT insight FROM dream_proposals ORDER BY id DESC LIMIT ?",
                    (NOVELTY_DREAM_LOOKBACK,),
                )
                priors.extend(row[0] for row in cur.fetchall())
        except Exception as e:
            logger.debug("dream novelty: prior-dream fetch failed: %s", e)

        try:
            if SOUL_PATH.exists():
                soul_text = SOUL_PATH.read_text()
                # Parse soul notes: lines like "[YYYY-MM-DD HH:MM] ..."
                # Keep the last 10 for comparison.
                note_lines = re.findall(
                    r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\][^\n]*",
                    soul_text,
                )
                priors.extend(note_lines[-10:])
                # Also compare against the full non-HARD-CONSTRAINT body
                # of soul.md. Dreams that echo content already pinned in
                # soul (e.g. applied #13 which put "65.6% frozen" into
                # identity) were slipping through because the note-line
                # regex misses prose-style additions. This prevents the
                # feedback loop: dream observation → applied to soul →
                # recalled next cycle → dream again about it.
                # Sliced into ~800-char windows so Jaccard isn't
                # dominated by unrelated soul material.
                body = soul_text
                for marker in ("HARD CONSTRAINTS", "TRUST COVENANT"):
                    idx = body.find(marker)
                    if idx > 0:
                        body = body[idx:]
                        break
                for i in range(0, len(body), 800):
                    chunk = body[i : i + 1600]  # 800-step with overlap
                    if chunk.strip():
                        priors.append(chunk)
        except Exception as e:
            logger.debug("dream novelty: soul-parse failed: %s", e)

        if not priors:
            return True  # nothing to compare against → novel

        max_overlap = 0.0
        for prior in priors:
            prior_set = self._tokenize(prior)
            if not prior_set:
                continue
            inter = len(cand_set & prior_set)
            union = len(cand_set | prior_set)
            if union == 0:
                continue
            jaccard = inter / union
            if jaccard > max_overlap:
                max_overlap = jaccard
                if max_overlap > NOVELTY_JACCARD_MAX:
                    break  # early exit — already too similar

        logger.debug(
            "dream novelty: max_jaccard=%.3f threshold=%.3f", max_overlap, NOVELTY_JACCARD_MAX
        )
        if max_overlap > NOVELTY_JACCARD_MAX:
            return False

        # Second-tier novelty: even when Jaccard is under threshold,
        # reject if the candidate's primary topic matches any of the
        # last NOVELTY_TOPIC_LOOKBACK dreams' primary topic AND the
        # Jaccard is still above the topic-level floor. Catches
        # "same topic rephrased" loops (e.g. five dreams about
        # disk-oscillation that each use different filler vocabulary).
        try:
            from core.cognition.topic_taxonomy import primary_topic as _primary_topic
        except Exception:
            return True  # topic helper unavailable — pass on first-tier
        cand_topic = _primary_topic(candidate.lower())
        if not cand_topic or cand_topic == "unknown":
            return True
        try:
            with self._lock, self._conn() as c:
                cur = c.execute(
                    "SELECT insight FROM dream_proposals ORDER BY id DESC LIMIT ?",
                    (NOVELTY_TOPIC_LOOKBACK,),
                )
                recent_topics = [_primary_topic((row[0] or "").lower()) for row in cur.fetchall()]
        except Exception as e:
            logger.debug("dream novelty: topic-lookback fetch failed: %s", e)
            return True
        if cand_topic in recent_topics and max_overlap >= NOVELTY_TOPIC_JACCARD_MIN:
            logger.info(
                "dream novelty: rejected on topic='%s' jaccard=%.3f (recent topics=%s)",
                cand_topic,
                max_overlap,
                recent_topics,
            )
            return False
        return True

    # ── proposal storage + lifecycle ────────────────────────────────
    def _store_proposal(self, insight: str) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO dream_proposals "
                "(created_at, insight, status, proposal_type) "
                "VALUES (?, ?, 'pending', 'append')",
                (time.time(), insight),
            )
            c.commit()
            return int(cur.lastrowid)

    def store_section_edit_proposal(
        self,
        insight: str,
        target_section: str,
        proposed_new_body: str,
        unified_diff: str,
    ) -> int:
        """Session 11s: store a section-replace proposal. Distinct from
        the default append-type proposals (which just grow soul.md via
        ``write_soul_note``). Section edits rewrite an existing
        ``## Header`` body with diff preview + approval.

        ``insight`` is the human-readable summary/rationale shown in the
        Telegram ``/edit_proposals`` list. ``target_section`` names the
        ``##`` section to replace. ``proposed_new_body`` is the full new
        body text. ``unified_diff`` is the pre-computed diff (generated
        once at propose time and stored to avoid re-running the diff
        at display time)."""
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO dream_proposals "
                "(created_at, insight, status, proposal_type, "
                " target_section, proposed_new_body, unified_diff) "
                "VALUES (?, ?, 'pending', 'section_replace', ?, ?, ?)",
                (time.time(), insight, target_section, proposed_new_body, unified_diff),
            )
            c.commit()
            return int(cur.lastrowid)

    def store_training_proposal(
        self,
        rationale: str,
        corpus_window: str = "all since last adapter",
        hyperparams: str = "",
    ) -> int:
        """Session 11u: store a training-run proposal. Maez proposes
        when she believes weight-level retraining would improve her
        cognition. the owner reviews via ``/train_proposals`` on Telegram
        and manually executes approved runs.

        Reuses the existing schema columns with training-specific
        semantics: ``insight`` = rationale, ``target_section`` =
        corpus_window, ``proposed_new_body`` = hyperparams JSON."""
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO dream_proposals "
                "(created_at, insight, status, proposal_type, "
                " target_section, proposed_new_body) "
                "VALUES (?, ?, 'pending', 'training_run', ?, ?)",
                (time.time(), rationale, corpus_window, hyperparams),
            )
            c.commit()
            prop_id = int(cur.lastrowid)

        logger.info("dream: training proposal #%d stored — %s", prop_id, rationale[:120])

        if self.telegram is not None:
            try:
                msg = (
                    f"🏋️ [TRAIN #{prop_id}]\n\n{rationale}\n\n"
                    f"Corpus: {corpus_window}\n"
                    f"/approve_train {prop_id}  ·  /reject_train {prop_id}"
                )
                # 2026-04-24 autonomous-surface audit F3: training
                # proposals are mostly deterministic, but they still
                # reach Telegram without an owner prompt. Keep every
                # autonomous surface behind the same output guard.
                try:
                    from core.safety.audited_output import audit_assistant_text

                    msg = audit_assistant_text(
                        msg,
                        surface="training_proposal",
                    )
                except Exception as _aud_exc:
                    logger.debug("dream: training proposal audit fail-open: %s", _aud_exc)
                self._send_telegram_notice(
                    msg,
                    source_ref="dream_state:training_proposal",
                )
            except Exception as e:
                logger.debug("dream: training proposal telegram send failed: %s", e)

        return prop_id

    def list_pending(self, proposal_type: Optional[str] = None) -> list[tuple[int, str, str]]:
        """Return [(id, created_at_iso, insight)] for pending proposals,
        oldest first. If ``proposal_type`` is given (``'append'`` or
        ``'section_replace'``), only proposals of that type are returned.
        """
        sql = "SELECT id, created_at, insight FROM dream_proposals WHERE status = 'pending'"
        params: tuple = ()
        if proposal_type is not None:
            sql += " AND proposal_type = ?"
            params = (proposal_type,)
        sql += " ORDER BY created_at ASC"
        with self._lock, self._conn() as c:
            cur = c.execute(sql, params)
            rows = cur.fetchall()
        return [
            (
                int(row[0]),
                datetime.fromtimestamp(row[1]).strftime("%Y-%m-%d %H:%M"),
                row[2],
            )
            for row in rows
        ]

    def get_proposal(self, prop_id: int) -> Optional[dict]:
        """Fetch a single proposal's full row as a dict, or None if absent."""
        with self._lock, self._conn() as c:
            cur = c.execute(
                "SELECT id, created_at, insight, status, applied_at, "
                "reject_reason, proposal_type, target_section, "
                "proposed_new_body, unified_diff "
                "FROM dream_proposals WHERE id = ?",
                (prop_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "id": int(row[0]),
            "created_at": float(row[1]),
            "insight": row[2],
            "status": row[3],
            "applied_at": row[4],
            "reject_reason": row[5],
            "proposal_type": row[6] or "append",
            "target_section": row[7],
            "proposed_new_body": row[8],
            "unified_diff": row[9],
        }

    def proposal_fingerprint(self, prop_id: int) -> dict[str, Any]:
        """Return the live proposal freshness fingerprint for S7 bridge cards.

        The S7 ceremony bridge binds a soul-write card to the proposal row that
        caused it. The bridge stores this fingerprint at seed time; the
        ratify-time freshness gate re-reads it from the live row. A status move,
        edit, or missing proposal therefore changes the card precondition.
        """

        proposal = self.get_proposal(prop_id)
        if proposal is None:
            return {"proposal_id": int(prop_id), "status": "absent"}
        content = {
            "insight": proposal.get("insight") or "",
            "target_section": proposal.get("target_section") or "",
            "proposed_new_body": proposal.get("proposed_new_body") or "",
            "unified_diff": proposal.get("unified_diff") or "",
        }
        content_blob = json.dumps(content, sort_keys=True, separators=(",", ":"))
        return {
            "proposal_id": int(prop_id),
            "proposal_type": str(proposal.get("proposal_type") or "append"),
            "status": str(proposal.get("status") or ""),
            "created_at": str(proposal.get("created_at") or ""),
            "content_hash": hashlib.sha256(content_blob.encode("utf-8")).hexdigest(),
        }

    def s7_apply_action_params(self, prop_id: int) -> dict[str, Any]:
        """Return the exact action params a dream apply will execute."""
        prop = self.get_proposal(prop_id)
        if prop is None:
            raise ValueError(f"dream #{prop_id} not found")
        if prop["proposal_type"] != "append":
            raise ValueError("/apply_dream only applies append proposals")
        return {"note": f"[DREAM] {prop['insight']}"}

    def build_apply_s7_envelope(
        self,
        prop_id: int,
        *,
        maez_voice_consultation_id: str | None = None,
    ):
        """Build the S7 request envelope for this stored dream proposal.

        The execution edge recomputes this from the DB row so authorization is
        bound to the actual pending work item, not to caller-supplied prose.
        """
        from core.governance import operator_user_boundary as s7

        prop = self.get_proposal(prop_id)
        if prop is None:
            raise ValueError(f"dream #{prop_id} not found")
        if prop["status"] != "pending":
            raise ValueError(f"dream #{prop_id} already {prop['status']}")
        if prop["proposal_type"] != "append":
            raise ValueError("/apply_dream only applies append proposals")
        params = self.s7_apply_action_params(prop_id)
        created = datetime.fromtimestamp(float(prop["created_at"]), tz=timezone.utc)
        expires = created + S7_DREAM_APPLY_ENVELOPE_TTL
        consultation_id = maez_voice_consultation_id or f"s7.1.apply_dream.voice.{prop_id}"
        precondition_hash = s7.canonical_hash(
            {
                "schema_version": "s7.1.apply_dream.precondition.v1",
                "proposal_id": prop_id,
                "proposal_type": prop["proposal_type"],
                "status": prop["status"],
                "created_at": prop["created_at"],
                "insight_hash": s7.canonical_hash({"insight": prop["insight"]}),
            }
        )
        return s7.build_work_request_envelope(
            request_id=f"s7.1.apply_dream.{prop_id}",
            action="write_soul_note",
            params=params,
            claimed_work_class="self_modification",
            requesting_subsystem="dream_state",
            closed_symptom_code="self_mod_requested",
            proposed_change_class="soul_change",
            why_self_fix_failed_class="needs_human_authority",
            affected_refs=("file:config/soul.md",),
            content_exposure_risk="bonded_content_ref",
            precondition_hash=precondition_hash,
            created_at=created.isoformat(),
            expires_at=expires.isoformat(),
            predicted_effect_class="behavior_change",
            rollback_path_class="revert_patch",
            maez_voice_consultation_id=consultation_id,
            free_text_ref_hash=s7.canonical_hash(
                {
                    "dream_proposal_id": prop_id,
                    "insight": prop["insight"],
                }
            ),
        )

    def s7_section_edit_action_params(self, prop_id: int) -> dict[str, Any]:
        """Return the exact action params a section-edit apply will execute."""
        prop = self.get_proposal(prop_id)
        if prop is None:
            raise ValueError(f"proposal #{prop_id} not found")
        if prop["proposal_type"] != "section_replace":
            raise ValueError("/apply_edit only applies section_replace proposals")
        target_name = prop["target_section"]
        new_body = prop["proposed_new_body"]
        if not target_name or new_body is None:
            raise ValueError(f"proposal #{prop_id} is missing target/body")
        return {
            "target_name": target_name,
            "new_body": new_body,
            "rationale": prop["insight"] or "",
        }

    def build_section_edit_s7_envelope(
        self,
        prop_id: int,
        *,
        maez_voice_consultation_id: str | None = None,
    ):
        """Build the S7 request envelope for a stored section-edit proposal."""
        from core.governance import operator_user_boundary as s7

        prop = self.get_proposal(prop_id)
        if prop is None:
            raise ValueError(f"proposal #{prop_id} not found")
        if prop["status"] != "pending":
            raise ValueError(f"proposal #{prop_id} already {prop['status']}")
        if prop["proposal_type"] != "section_replace":
            raise ValueError("/apply_edit only applies section_replace proposals")
        params = self.s7_section_edit_action_params(prop_id)
        created = datetime.fromtimestamp(float(prop["created_at"]), tz=timezone.utc)
        expires = created + S7_DREAM_APPLY_ENVELOPE_TTL
        consultation_id = maez_voice_consultation_id or f"s7.1.apply_edit.voice.{prop_id}"
        precondition_hash = s7.canonical_hash(
            {
                "schema_version": "s7.1.apply_edit.precondition.v1",
                "proposal_id": prop_id,
                "proposal_type": prop["proposal_type"],
                "status": prop["status"],
                "created_at": prop["created_at"],
                "target_section": prop["target_section"],
                "proposed_new_body_hash": s7.canonical_hash(
                    {"proposed_new_body": prop["proposed_new_body"]}
                ),
                "unified_diff_hash": s7.canonical_hash(
                    {"unified_diff": prop["unified_diff"] or ""}
                ),
            }
        )
        return s7.build_work_request_envelope(
            request_id=f"s7.1.apply_edit.{prop_id}",
            action="edit_soul_section",
            params=params,
            claimed_work_class="self_modification",
            requesting_subsystem="dream_state",
            closed_symptom_code="self_mod_requested",
            proposed_change_class="soul_change",
            why_self_fix_failed_class="needs_human_authority",
            affected_refs=("file:config/soul.md",),
            content_exposure_risk="bonded_content_ref",
            precondition_hash=precondition_hash,
            created_at=created.isoformat(),
            expires_at=expires.isoformat(),
            predicted_effect_class="behavior_change",
            rollback_path_class="revert_patch",
            maez_voice_consultation_id=consultation_id,
            free_text_ref_hash=s7.canonical_hash(
                {
                    "section_edit_proposal_id": prop_id,
                    "target_section": prop["target_section"],
                    "insight": prop["insight"],
                }
            ),
        )

    def _consume_s7_execution_authorization_for_envelope(
        self,
        *,
        envelope: object,
        action_params: dict[str, Any],
        s7_execution_authorization: object | None,
        missing_message: str,
    ) -> tuple[object | None, str | None]:
        from core.governance import operator_user_boundary as s7

        if not isinstance(s7_execution_authorization, s7.S7ExecutionAuthorization):
            return None, missing_message
        rendered = s7_execution_authorization.rendered
        action_params_hash = s7.canonical_hash(action_params)
        if rendered.request_id != envelope.request_id:
            return None, "S7 execution authorization does not match this guarded request"
        action_matches = envelope.action == rendered.action
        if not action_matches:
            return None, "S7 execution authorization does not match this guarded request"
        if (
            s7_execution_authorization.rendered.request_envelope_hash
            != s7.work_request_envelope_hash(envelope)
        ):
            return None, "S7 execution authorization envelope hash mismatch"
        if s7_execution_authorization.action_params_hash != action_params_hash:
            return None, "S7 execution authorization action hash mismatch"
        if s7_execution_authorization.precondition_hash != envelope.precondition_hash:
            return None, "S7 execution authorization precondition mismatch"
        grant, _result = s7_execution_authorization.store.consume_for_execution(
            s7_execution_authorization.artifact_id,
            rendered=s7_execution_authorization.rendered,
            action_params_hash=action_params_hash,
            authority_context=s7_execution_authorization.authority_context,
            precondition_hash=envelope.precondition_hash,
            derived_work_class=envelope.derived_work_class,
            derived_aggregation_group=envelope.derived_aggregation_group,
            now=s7_execution_authorization.now,
            covenant_ceremony_evidence=(
                s7_execution_authorization.covenant_ceremony_evidence
            ),
        )
        if not isinstance(grant, s7.S7ExecutionGrant):
            return None, "S7 execution authorization could not be consumed"
        return grant, None

    def apply_proposal(
        self,
        prop_id: int,
        *,
        s7_execution_authorization: object | None = None,
    ) -> tuple[bool, str]:
        """Apply a proposal: write it to soul.md via action_engine and
        mark the DB row as 'applied'. Returns (ok, message)."""
        prop = self.get_proposal(prop_id)
        if prop is None:
            return False, f"dream #{prop_id} not found"
        if prop["status"] != "pending":
            return False, f"dream #{prop_id} already {prop['status']}"

        insight = prop["insight"]
        note = f"[DREAM] {insight}"

        if self.action_engine is None:
            return False, "action_engine not available"
        grant, error = self._consume_s7_execution_authorization_for_envelope(
            envelope=self.build_apply_s7_envelope(prop_id),
            action_params=self.s7_apply_action_params(prop_id),
            s7_execution_authorization=s7_execution_authorization,
            missing_message="S7 execution authorization required before /apply_dream soul write",
        )
        if error is not None:
            return False, error

        try:
            result = self.action_engine.write_soul_note(note, s7_execution_grant=grant)
        except Exception as e:
            return False, f"write_soul_note failed: {e!r}"

        # The ActionEngine returns an ActionResult-ish object. A refusal is a
        # truthy object with success=False, so check that contract before the
        # legacy string-return fallback.
        if getattr(result, "success", None) is False:
            msg = (getattr(result, "error", "") or getattr(result, "output", "") or "").strip()
            suffix = f": {msg}" if msg else ""
            return False, f"soul write rejected for #{prop_id}{suffix}"
        ok = result is not False and result is not None

        if ok:
            with self._lock, self._conn() as c:
                c.execute(
                    "UPDATE dream_proposals SET status = 'applied', applied_at = ? WHERE id = ?",
                    (time.time(), prop_id),
                )
                c.commit()
            logger.info("dream: proposal #%d applied to soul.md", prop_id)
            return True, f"dream #{prop_id} applied to soul.md"
        return False, f"soul write rejected for #{prop_id}"

    def apply_section_edit_proposal(
        self,
        prop_id: int,
        *,
        s7_execution_authorization: object | None = None,
    ) -> tuple[bool, str]:
        """Session 11s: apply a section-replace proposal.

        Looks up a stored ``section_replace`` proposal, reconstructs a
        ``soul_editor.Proposal`` from the row, and delegates to
        ``action_engine.edit_soul_section`` (Tier 0 action). On success,
        marks the DB row as 'applied'. The soul watcher thread picks up
        the MD5 change within 10s and hot-reloads the system prompt.
        """
        prop = self.get_proposal(prop_id)
        if prop is None:
            return False, f"proposal #{prop_id} not found"
        if prop["status"] != "pending":
            return False, f"proposal #{prop_id} already {prop['status']}"
        if prop["proposal_type"] != "section_replace":
            return False, (
                f"proposal #{prop_id} is type {prop['proposal_type']!r}, "
                f"not 'section_replace' — use /apply_dream instead"
            )
        target_name = prop["target_section"]
        new_body = prop["proposed_new_body"]
        if not target_name or new_body is None:
            return False, f"proposal #{prop_id} is missing target/body"

        if self.action_engine is None:
            return False, "action_engine not available"
        grant, error = self._consume_s7_execution_authorization_for_envelope(
            envelope=self.build_section_edit_s7_envelope(prop_id),
            action_params=self.s7_section_edit_action_params(prop_id),
            s7_execution_authorization=s7_execution_authorization,
            missing_message="S7 execution authorization required before /apply_edit soul write",
        )
        if error is not None:
            return False, error

        # Delegate to ActionEngine.edit_soul_section — it re-runs
        # propose_replacement against the CURRENT soul.md through
        # soul_editor, which does its own stale-check, required-phrase
        # check, backup, and atomic write.
        try:
            result = self.action_engine.edit_soul_section(
                target_name=target_name,
                new_body=new_body,
                rationale=prop["insight"] or "",
                s7_execution_grant=grant,
            )
        except Exception as e:
            return False, f"edit_soul_section failed: {e!r}"

        ok = bool(getattr(result, "success", False))
        msg = (result.output if ok else result.error) or ""

        if ok:
            with self._lock, self._conn() as c:
                c.execute(
                    "UPDATE dream_proposals SET status = 'applied', applied_at = ? WHERE id = ?",
                    (time.time(), prop_id),
                )
                c.commit()
            logger.info("dream: section-edit proposal #%d applied to soul.md", prop_id)
            return True, f"edit #{prop_id} applied: {msg}"
        return False, f"section edit rejected for #{prop_id}: {msg}"

    def reject_proposal(self, prop_id: int, reason: str = "manual") -> tuple[bool, str]:
        """Mark a proposal as rejected. No soul edit."""
        prop = self.get_proposal(prop_id)
        if prop is None:
            return False, f"dream #{prop_id} not found"
        if prop["status"] != "pending":
            return False, f"dream #{prop_id} already {prop['status']}"
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE dream_proposals SET status = 'rejected', reject_reason = ? WHERE id = ?",
                (reason, prop_id),
            )
            c.commit()
        logger.info("dream: proposal #%d rejected (%s)", prop_id, reason)
        hook = getattr(self, "scar_hook", None)
        if callable(hook):
            try:
                hook(prop_id=prop_id, reason=reason)
            except Exception as exc:
                logger.debug("dream scar hook skipped for proposal #%d: %s", prop_id, exc)
        return True, f"dream #{prop_id} rejected"

    def mark_applied(self, prop_id: int, *, source: str = "manual") -> tuple[bool, str]:
        """Mark a proposal as applied after an external guarded write succeeds.

        S7 ceremony bridge executes the soul write through the self-mod-dialog
        action path rather than through ``apply_proposal``/``apply_section``.
        This link-back records that the originating proposal is no longer
        pending, but only after the guarded action has already succeeded.
        """

        prop = self.get_proposal(prop_id)
        if prop is None:
            return False, f"dream #{prop_id} not found"
        if prop["status"] != "pending":
            return False, f"dream #{prop_id} already {prop['status']}"
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE dream_proposals SET status = 'applied', applied_at = ? WHERE id = ?",
                (time.time(), prop_id),
            )
            c.commit()
        logger.info("dream: proposal #%d marked applied via %s", prop_id, source)
        return True, f"dream #{prop_id} marked applied"
