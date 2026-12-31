# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Evidence-envelope builder (Slice 3 proper, 2026-05-07).

Implements the ratified contracts from
``docs/slices/legacy/3-0d-token-budget.md``:

  §1   3K-token total cap → 12K-char enforcement (chars_per_token=4)
  §2   Per-section caps (tool_results 8x200, claimable 15x100,
       forbidden 8x80, self_history 5x200, signals 12x30 each)
  §3   Truncation order: tool_result body → claimable → self_history,
       preserving forbidden + signals.
  §3a  Minimal-envelope fallback when steps 1-5 still over cap.
  §4   ``maez.envelope`` WARNING log per truncation event.
  §5   Tool-result entry shape: ``name``, ``status``, ``tool_call_id``,
       ``summary``.
  §6   Builder owns caps + telemetry; class-level ``MAX_*`` constants
       so audit can introspect; ``envelope_chars_final`` stamped.
  §7   ``MAEZ_EVIDENCE_ENVELOPE_BUDGET_TOKENS`` (default 3000) and
       ``MAEZ_EVIDENCE_ENVELOPE_DISABLED`` honored.

The output dict passes :func:`core.ledger.envelope_schema.validate_envelope`.
A backward-compat free function :func:`build_envelope` instantiates
the class once per call — earlier callers (slice 3 foundation) keep
working unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from core.cognition import self_chronology as _sc
from core.ledger import envelope_schema as _es
from core.ledger import recent_turns as _rt

__all__ = [
    "BoundedEnvelopeBuilder",
    "build_envelope",
    "default_ledger_db_path",
    "render_envelope_for_prompt",
    "verify_reply_chronology",
    "resolve_recall_cap_chars",
    "DEFAULT_SELF_HISTORY_LIMIT",
    "ENVELOPE_SCHEMA_VERSION",
]


def _chronology_enabled() -> bool:
    return os.environ.get("MAEZ_SELF_CHRONOLOGY_ENVELOPE") == "1"


def _events(records: Iterable[_sc.SelfEvent | Mapping]) -> Iterable[_sc.SelfEvent]:
    """Project only witnessed fields, including the Workshop's public aliases."""
    for row in records:
        if isinstance(row, _sc.SelfEvent):
            yield row
            continue
        kind = row["kind"]
        if kind in ("skill_attempt", "apprentice_run"):
            # A solve's attempt_id identifies its training, never the run.
            event_id = row.get("id", row.get("attempt_id") if kind == "skill_attempt" else None)
            row = dict(id=event_id, at=row.get("at", row.get("recorded_at")))
        yield _sc.SelfEvent.from_record(kind, row)


def verify_reply_chronology(
    draft_text: str,
    self_events: Iterable[_sc.SelfEvent | Mapping],
    *,
    owner_tz: ZoneInfo | None = None,
) -> tuple[_sc.ChronologyViolation, ...]:
    """Check claims independently of rendering. Bare clocks need a caller zone."""
    return _sc.verify_draft_chronology(draft_text, _events(self_events), draft_tz=owner_tz)


def _event_label(event: _sc.SelfEvent) -> str:
    label = f"{event.kind} #{event.id} at {event.at.isoformat()}"
    if event.end_at != event.at:
        label += f" until {event.end_at.isoformat()}"
    return label


def _chronology_lines(events: tuple[_sc.SelfEvent, ...], offset: int) -> Iterable[str]:
    if len(events) == 1:
        yield f"seq#{events[0].seq} {_event_label(events[0])}"
    # The relation helper reindexes its bounded input. Keep the original spine ranks.
    for pair in _sc.compute_temporal_relations(events):
        if not pair.seq_a_lt_seq_b:
            continue
        a, b = pair.a, pair.b
        # A rank tie-break or an overlapping interval is not strict precedence.
        link = " < " if pair.relation == "PRECEDES" else ", "
        journal = pair.journal_precedes
        yield (
            f"seq#{offset + a.seq}{link}seq#{offset + b.seq} {pair.relation} "
            f"Δt={pair.delta_seconds}s | {_event_label(a)} | {_event_label(b)}"
            + (f" | journal_precedes={str(journal).lower()}" if journal is not None else "")
        )


def _coverage_line(coverage: _sc.ApertureCoverage) -> str:
    status = "exhaustive" if coverage.exhaustive else "partial"
    counts = f"[{coverage.observed_count}/{coverage.total_count}]"
    matches = "" if coverage.match_count is None else f" matches={coverage.match_count}"
    return f"{coverage.scope} {status} {counts}{matches}"


def default_ledger_db_path() -> str | None:
    """Resolve the canonical ledger DB path for callers that don't
    already have a daemon-scoped reference.

    Returns ``MAEZ_LEDGER_DB_PATH`` if set and the file exists; else
    ``<maez_home>/memory/ledger.db`` if it exists; else ``None``.
    Builder semantics treat ``None`` as "no self_history available
    this turn" — best-effort grounding, never raises.
    """
    raw = os.environ.get("MAEZ_LEDGER_DB_PATH")
    if raw and os.path.exists(raw):
        return raw
    try:
        from pathlib import Path as _Path
        from core.infra.paths import home as _maez_home

        path = _Path(_maez_home()) / "memory" / "ledger.db"
        return str(path) if path.exists() else None
    except Exception:
        return None


def render_envelope_for_prompt(envelope: dict | None) -> str:
    """Render the LEDGER_ENVELOPE_SCHEMA §3.2 constraint block.

    The block is what the daemon injects into the LLM's generation
    prompt so the model sees, BEFORE generating, what's permitted and
    what's forbidden. Returns ``""`` when the envelope is None
    (disabled bypass) or carries no constraints — keeps the prompt
    identical to legacy in those cases. The block itself looks like::

        [EVIDENCE ENVELOPE — TURN <turn_id>]
        You may claim:
          - "owner is at his desk"  (observed)
          - "owner asked about X"   (owner-said)
        You may NOT claim:
          - anything about the calendar (signal absent: calendar)
        If you must speak about a forbidden topic, name the absence
        instead of confabulating.
        [END ENVELOPE]
    """
    if envelope is None:
        return ""

    claimable = envelope.get("claimable") or []
    forbidden = envelope.get("forbidden") or []
    tool_results = envelope.get("tool_results") or []
    self_history = envelope.get("self_history") or []
    signals_present = envelope.get("signals_present") or []
    signals_absent = envelope.get("signals_absent") or []
    truncated = envelope.get("_truncated") is True
    chronology = coverage = ()
    if _chronology_enabled():
        chronology = envelope.get("self_chronology") or ()
        coverage = envelope.get("aperture_coverage") or ()

    if (
        not tool_results
        and not claimable
        and not forbidden
        and not self_history
        and not signals_present
        and not signals_absent
        and not chronology
        and not coverage
        and not truncated
    ):
        return ""

    turn_id = envelope.get("turn_id") or ""
    header = f"[EVIDENCE ENVELOPE — TURN {turn_id}]" if turn_id else "[EVIDENCE ENVELOPE]"
    if truncated:
        header += " (truncated)"

    lines = [header]

    if tool_results:
        lines.append("Tool results available:")
        for t in tool_results:
            name = t.get("name") or "tool"
            status = t.get("status") or "unknown"
            call_id = t.get("tool_call_id") or ""
            summary = t.get("summary") or ""
            call_part = f" [{call_id}]" if call_id else ""
            summary_part = f": {summary}" if summary else ""
            lines.append(f"  - {name}{call_part} status={status}{summary_part}")

    if claimable:
        claimable_lines = []
        for c in claimable:
            text = c.get("text") or c.get("fact") or ""
            if not text:
                # Skip degenerate entries — emitting `  - ""` produces
                # a malformed prompt-block line the model has no way
                # to act on. Reviewer-flagged 2026-05-07.
                continue
            prov = c.get("provenance") or ""
            evidence = c.get("evidence") or c.get("evidence_refs") or ""
            tail_bits = []
            if prov:
                tail_bits.append(str(prov))
            if evidence:
                # JSON-shape structured evidence (dict/list) for the
                # model rather than Python repr — single-quoted keys
                # confuse downstream JSON-aware tooling. Fall back to
                # str() for non-JSON-able payloads.
                if isinstance(evidence, (dict, list)):
                    try:
                        tail_bits.append(
                            json.dumps(evidence, default=str, ensure_ascii=False),
                        )
                    except (TypeError, ValueError):
                        tail_bits.append(str(evidence))
                else:
                    tail_bits.append(str(evidence))
            tail = f"  ({'; '.join(tail_bits)})" if tail_bits else ""
            claimable_lines.append(f'  - "{text}"{tail}')
        if claimable_lines:
            lines.append("You may claim:")
            lines.extend(claimable_lines)

    if coverage:
        lines.append("Aperture coverage (observed/total):")
        lines.extend(f"  - {line}" for line in coverage)

    if chronology:
        lines.append("Self-chronology (UTC, Δt between starts):")
        lines.extend(f"  - {line}" for line in chronology)

    if self_history:
        lines.append("Prior Maez utterances:")
        for h in self_history:
            kind = h.get("kind") or "model_reply"
            summary = h.get("utterance_summary") or ""
            if not summary:
                continue
            stage = h.get("lifecycle_stage") or ""
            stage_label = "pre-birth / build-stage" if stage == "gestation" else stage
            stage_part = f" ({stage_label})" if stage_label else ""
            lines.append(f"  - {kind}{stage_part}: {summary}")

    if signals_present:
        lines.append("Signals present:")
        for s in signals_present:
            if s:
                lines.append(f"  - {s}")

    forbidden_lines = []
    for f in forbidden:
        topic = f.get("topic") or f.get("text") or f.get("fact") or ""
        reason = f.get("reason") or ""
        if topic:
            tail = f" (signal absent: {reason})" if reason else ""
            forbidden_lines.append(f"  - anything about {topic}{tail}")
    for s in signals_absent:
        if s and not any(s in line for line in forbidden_lines):
            forbidden_lines.append(f"  - anything about {s} (signal absent: {s})")

    if forbidden_lines:
        lines.append("You may NOT claim:")
        lines.extend(forbidden_lines)
        lines.append(
            "If you must speak about a forbidden topic, name the absence instead of confabulating."
        )

    lines.append("[END ENVELOPE]")
    return "\n".join(lines)


# Matches the ledger meta.schema_version (see migrations/0001_init.sql
# and core.ledger.migrate). Bumped only when the envelope wire shape
# breaks back-compat. Slice 3 proper (2026-05-07) keeps version 1.
ENVELOPE_SCHEMA_VERSION = 1


# Slice 3.0d §1: the recall cap reduces from 60K → 52K when an
# envelope will be present in the prompt. Disabled mode reverts to
# the legacy 60K. Single decision point so daemon recall builder and
# any other caller produce the same number for the same condition.
def resolve_recall_cap_chars() -> int:
    """Return the recall-block char cap to use this turn.

    Per SLICE_3_0d §1: 52_000 chars (≈13K tokens) when an envelope
    will appear in the prompt; 60_000 chars (legacy) when
    ``MAEZ_EVIDENCE_ENVELOPE_DISABLED=1``. Override the with-envelope
    value via ``MAEZ_RECALL_CAP_WITH_ENVELOPE_CHARS``. Invalid values
    fall back to the default.
    """
    if os.environ.get("MAEZ_EVIDENCE_ENVELOPE_DISABLED") == "1":
        return 60_000
    raw = os.environ.get("MAEZ_RECALL_CAP_WITH_ENVELOPE_CHARS")
    if raw is None:
        return 52_000
    try:
        value = int(raw)
    except ValueError:
        _log.warning(
            "maez.envelope: invalid MAEZ_RECALL_CAP_WITH_ENVELOPE_CHARS=%r — using default 52000",
            raw,
        )
        return 52_000
    if value < 0:
        # Negative values were silently clamped to 0 pre-2026-05-07,
        # producing an empty memory block with no operator signal.
        # Reviewer-flagged: warn + return the default rather than
        # honor a nonsensical override.
        _log.warning(
            "maez.envelope: invalid negative "
            "MAEZ_RECALL_CAP_WITH_ENVELOPE_CHARS=%d — using default 52000",
            value,
        )
        return 52_000
    return value


_log = logging.getLogger("maez.envelope")


# Slice 3.0d §2 cap for self_history rows when builder populates
# from the ledger. Same as MAX_SELF_HISTORY on the class — kept as
# a module-level alias for the free-function call sites.
DEFAULT_SELF_HISTORY_LIMIT = 5


def _has_turns_table(db_path: str) -> bool:
    """Return True iff ``db_path`` is an initialized ledger DB.

    A present-but-empty ``memory/ledger.db`` is expected before ledger
    writes are authorized. Treat that as "self_history unavailable" rather
    than logging a schema failure on every generation turn.
    """
    if not db_path or not os.path.exists(db_path):
        return False
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'turns' LIMIT 1"
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except Exception:
        # Let the normal recent_turns path handle and log real DB errors.
        return True


def _truncate(text: str, n: int) -> str:
    text = text.strip() if isinstance(text, str) else ""
    if len(text) <= n:
        return text
    return text[: n - 1] + "…"


class BoundedEnvelopeBuilder:
    """Single source of truth for envelope construction + budget
    enforcement. Per memo §6, all caps live on this class as
    ``MAX_*`` constants so the audit layer can introspect them
    without parsing the memo.

    The class is stateless across builds — each :meth:`build` call is
    a self-contained construction. Reusing one instance is fine; so
    is constructing fresh per call. The free function
    :func:`build_envelope` does the latter.
    """

    # ── §2 per-section caps ────────────────────────────────────────
    MAX_TOOL_RESULTS = 8
    MAX_TOOL_RESULT_SUMMARY_CHARS = 200
    MAX_CLAIMABLE = 15
    MAX_CLAIMABLE_ENTRY_CHARS = 100
    MAX_FORBIDDEN = 8
    MAX_FORBIDDEN_ENTRY_CHARS = 80
    MAX_SELF_HISTORY = 5
    MAX_SELF_HISTORY_SUMMARY_CHARS = _es.SELF_HISTORY_SUMMARY_MAX  # 200
    MAX_SIGNALS = 12
    MAX_SIGNAL_ENTRY_CHARS = 30
    MAX_SELF_EVENTS = 12  # bound directed pairs before materializing them
    MAX_APERTURES = 12

    # ── §3a minimal-envelope fallback floor caps ───────────────────
    MAX_FALLBACK_TOOLS = 8
    MAX_FALLBACK_FORBIDDEN = 8
    MAX_FALLBACK_SIGNALS_CHARS = 480

    # ── §7 conversion + defaults ───────────────────────────────────
    CHARS_PER_TOKEN = 4
    DEFAULT_TOKEN_CAP = 3000

    def _resolved_token_cap(self, override: int | None) -> int:
        if override is not None:
            return max(0, int(override))
        env = os.environ.get("MAEZ_EVIDENCE_ENVELOPE_BUDGET_TOKENS")
        if env:
            try:
                return max(0, int(env))
            except ValueError:
                _log.warning(
                    "maez.envelope: invalid "
                    "MAEZ_EVIDENCE_ENVELOPE_BUDGET_TOKENS=%r — using default",
                    env,
                )
        return self.DEFAULT_TOKEN_CAP

    @staticmethod
    def _disabled_env() -> bool:
        return os.environ.get("MAEZ_EVIDENCE_ENVELOPE_DISABLED") == "1"

    def build(
        self,
        *,
        ledger_db_path: str | None,
        signals_present: Iterable[str],
        signals_absent: Iterable[str],
        tool_results: Iterable[dict],
        claimable: Iterable[dict] | None = None,
        forbidden: Iterable[dict] | None = None,
        self_history_limit: int | None = None,
        tenant_id: str = "owner",
        turn_id: str | None = None,
        token_cap: int | None = None,
        char_cap: int | None = None,
        recall_gestation: str = "user",
        self_events: Iterable[_sc.SelfEvent | Mapping] | None = None,
        apertures: Iterable[_sc.ApertureCoverage] | None = None,
    ) -> dict | None:
        """Build a §3-shape evidence envelope with all caps applied.

        Returns a dict that always passes ``validate_envelope`` —
        EXCEPT when the bypass env var is set, in which case returns
        ``None`` (per memo §7: "skip envelope construction entirely").
        Callers MUST check for ``None`` and fall through to the legacy
        signals path; passing a degenerate empty envelope under
        ``judge()``'s full-takeover semantics would erase legacy
        signals — the opposite of what an emergency bypass should do.

        ``turn_id`` flows into telemetry (§4 required field). ``token_cap``
        / ``char_cap`` override env-var configuration (test ergonomics);
        ``char_cap`` wins if both supplied.

        With MAEZ_SELF_CHRONOLOGY_ENVELOPE=1, callers may supply events
        from one provenance partition and coverage for the same context.
        No journal reads or draft verification are triggered by that flag.
        """
        if self._disabled_env():
            return None

        # ── resolve cap arithmetic (tokens → chars) ────────────────
        if char_cap is None:
            tcap = self._resolved_token_cap(token_cap)
            ccap = tcap * self.CHARS_PER_TOKEN
        else:
            ccap = max(0, int(char_cap))
            tcap = ccap // self.CHARS_PER_TOKEN

        include_chronology = _chronology_enabled() and (
            self_events is not None or apertures is not None
        )
        measure = self._envelope_chars
        if include_chronology:
            ccap = min(ccap, self.DEFAULT_TOKEN_CAP * self.CHARS_PER_TOKEN)
            tcap = ccap // self.CHARS_PER_TOKEN
            measure = self._delivery_chars

        sh_limit = (
            self.MAX_SELF_HISTORY
            if self_history_limit is None
            else min(self_history_limit, self.MAX_SELF_HISTORY)
        )

        # ── §2 per-section soft caps (count + per-entry text) ──────
        # Each normalizer returns (capped, uncapped, drops). The
        # uncapped variant is the same shape-cleaned list with NO
        # count/text caps applied — used to compute real
        # envelope_chars_before for telemetry (§4 contract: per-
        # section logs must carry actual envelope sizes, not -1
        # sentinels).
        tr_cap, tr_un, tr_drops = self._normalize_tool_results(tool_results)
        cl_cap, cl_un, cl_drops = self._normalize_claimable(claimable or [])
        fb_cap, fb_un, fb_drops = self._normalize_forbidden(forbidden or [])
        sh_cap = self._populate_self_history(
            ledger_db_path,
            limit=sh_limit,
            tenant_id=tenant_id,
            recall_gestation=recall_gestation,
        )
        sp_cap, sp_un, sp_drops = self._normalize_signals(signals_present)
        sa_cap, sa_un, sa_drops = self._normalize_signals(signals_absent)

        # §3.1 schema-doc metadata: schema_version always present;
        # built_at always present (build-time wall clock);
        # turn_id when supplied. Permissive validate_envelope tolerates
        # these unknowns even though they're not in its slot list.
        env: dict = {
            "schema_version": ENVELOPE_SCHEMA_VERSION,
            "built_at": time.time(),
            "tool_results": tr_cap,
            "claimable": cl_cap,
            "forbidden": fb_cap,
            "self_history": sh_cap,
            "signals_present": sp_cap,
            "signals_absent": sa_cap,
        }
        if turn_id:
            env["turn_id"] = turn_id
        before_chars = measure(env)

        # Per-section telemetry: for each section that took a cap,
        # envelope_chars_before = total chars if THIS section were
        # uncapped (other sections at their capped size);
        # envelope_chars_after = current envelope chars.
        for name, uncapped, drops in (
            ("tool_results", tr_un, tr_drops),
            ("claimable", cl_un, cl_drops),
            ("forbidden", fb_un, fb_drops),
            ("signals_present", sp_un, sp_drops),
            ("signals_absent", sa_un, sa_drops),
        ):
            if drops["entries"] == 0 and drops["chars"] == 0:
                continue
            hyp = dict(env)
            hyp[name] = uncapped
            chars_before_sec = measure(hyp)
            self._emit_truncation(
                section=name,
                truncation_kind="per_section_cap",
                dropped_entries=drops["entries"],
                dropped_chars=drops["chars"],
                envelope_chars_before=chars_before_sec,
                envelope_chars_after=before_chars,
                char_cap=ccap,
                token_cap=tcap,
                cap_hit="per_section",
                turn_id=turn_id,
            )

        # ── §3 total-cap truncation ────────────────────────────────
        if before_chars > ccap:
            env = self._apply_total_cap_order(
                env,
                measure=measure,
                char_cap=ccap,
                token_cap=tcap,
                turn_id=turn_id,
            )

        # ── §3a minimal fallback if still over ─────────────────────
        after_chars = measure(env)
        if after_chars > ccap:
            env = self._minimal_fallback(
                env,
                measure=measure,
                char_cap=ccap,
                token_cap=tcap,
                turn_id=turn_id,
                before_chars=after_chars,
            )
        elif include_chronology:
            self._add_chronology(env, self_events or (), apertures or (), ccap, tcap)

        self._stamp_chars_final(env)
        return env

    def _delivery_chars(self, env: dict) -> int:
        """Include the size stamp and the prompt's headings in the opt-in budget."""
        stamped = env.copy()
        self._stamp_chars_final(stamped)
        return max(stamped["envelope_chars_final"], len(render_envelope_for_prompt(env)))

    def _add_chronology(self, env, self_events, apertures, char_cap, token_cap):
        # Decision 29 / ADR 0034, DNS §2. Keep the newest events, but check
        # identity conflicts and determine monotonic ranks over the whole set.
        events = _sc.SelfChronologySpine(_events(self_events)).events
        offset = max(0, len(events) - self.MAX_SELF_EVENTS)
        scans = [_coverage_line(a) for a in apertures]
        if scans:
            env["aperture_coverage"] = scans[:self.MAX_APERTURES]
        if events:
            env["self_chronology"] = list(_chronology_lines(events[offset:], offset))

        def log_drop(section, kind, count, before):
            after = self._delivery_chars(env)
            self._emit_truncation(
                section=section,
                truncation_kind=f"{kind}_cap",
                dropped_entries=count,
                dropped_chars=max(0, before - after),
                envelope_chars_before=before,
                envelope_chars_after=after,
                char_cap=char_cap,
                token_cap=token_cap,
                cap_hit=kind,
                turn_id=env.get("turn_id"),
            )

        # Count omitted witnesses as single facts, without expanding an
        # arbitrarily large journal into a quadratic set of discarded pairs.
        for section, omitted in (
            ("self_chronology", [_event_label(e) for e in events[:offset]]),
            ("aperture_coverage", scans[self.MAX_APERTURES:]),
        ):
            if omitted:
                env["_truncated"] = True
                full = {**env, section: env[section] + omitted}
                log_drop(section, "per_section", len(omitted), self._delivery_chars(full))

        # Only spend space left by the ordinary evidence. Drop whole pairs
        # before coverage so a partial scan cannot silently look exhaustive.
        for section in ("self_chronology", "aperture_coverage"):
            rows = env.get(section)
            if not rows:
                continue
            before = self._delivery_chars(env)
            if before <= char_cap:
                break
            env["_truncated"] = True
            # Find the longest suffix that fits, retaining the most recent pair.
            low, high = 1, len(rows)
            while low < high:
                mid = (low + high) // 2
                env[section] = rows[mid:]
                if self._delivery_chars(env) > char_cap:
                    low = mid + 1
                else:
                    high = mid
            if low == len(rows):
                del env[section]
            else:
                env[section] = rows[low:]
            log_drop(section, "total", low, before)
        if self._delivery_chars(env) > char_cap:
            env.pop("_truncated", None)

    @staticmethod
    def _stamp_chars_final(env: dict) -> None:
        """Per memo §6, ``envelope_chars_final`` records the actual
        delivered envelope size — i.e. the JSON length INCLUDING the
        stamp itself. The value depends on its own digit count, so we
        fixed-point iterate until stable. Converges in ≤ 2 iterations
        for any envelope under ~10^9 chars."""
        env["envelope_chars_final"] = 0
        for _ in range(4):
            measured = len(json.dumps(env, sort_keys=True, ensure_ascii=False))
            if measured == env["envelope_chars_final"]:
                return
            env["envelope_chars_final"] = measured

    # SLICE_3_0d §5: tool_results.summary compression.
    # Limits applied per summary type:
    MAX_DICT_VALUE_CHARS = 80
    MAX_LIST_ITEMS = 3

    @classmethod
    def _compress_summary(cls, raw):
        """Compress a single tool_result.summary per memo §5.

        Returns (compressed_value, chars_dropped).
          * dict  → keep keys; truncate each str value past 80 chars
          * list  → keep first 3 items; append "(+M more dropped)"
          * str   → head-truncate to 200 chars + "…"
          * other → coerce via str() then string rule
        """
        if isinstance(raw, dict):
            saved = 0
            out = {}
            for k, v in raw.items():
                if isinstance(v, str) and len(v) > cls.MAX_DICT_VALUE_CHARS:
                    saved += len(v) - cls.MAX_DICT_VALUE_CHARS
                    out[k] = _truncate(v, cls.MAX_DICT_VALUE_CHARS)
                else:
                    out[k] = v
            return out, saved
        if isinstance(raw, list):
            if len(raw) <= cls.MAX_LIST_ITEMS:
                return list(raw), 0
            kept = list(raw[: cls.MAX_LIST_ITEMS])
            dropped_count = len(raw) - cls.MAX_LIST_ITEMS
            kept.append(f"(+{dropped_count} more dropped)")
            # "saved" tracks chars not delivered (rough estimate via
            # JSON length of the dropped tail) so per-section
            # telemetry stays honest.
            saved = len(json.dumps(raw[cls.MAX_LIST_ITEMS :], ensure_ascii=False))
            return kept, saved
        if isinstance(raw, str):
            if len(raw) > cls.MAX_TOOL_RESULT_SUMMARY_CHARS:
                saved = len(raw) - cls.MAX_TOOL_RESULT_SUMMARY_CHARS
                return _truncate(raw, cls.MAX_TOOL_RESULT_SUMMARY_CHARS), saved
            return raw, 0
        return cls._compress_summary(str(raw))

    # ── per-section normalizers ────────────────────────────────────
    # All normalizers return (capped, uncapped, drops). They do NOT
    # emit telemetry — the orchestrator in build() does that with
    # real envelope_chars_before/after computed via substitution.
    def _normalize_tool_results(
        self,
        items,
    ) -> tuple[list[dict], list[dict], dict]:
        items_list = list(items or [])
        # Uncapped: shape-cleaned, no count/summary caps. Same shape
        # rules as capped (drop non-dicts, keep memo §5 keys) so the
        # substitution measurement is apples-to-apples.
        uncapped: list[dict] = []
        for it in items_list:
            if not isinstance(it, dict):
                continue
            entry: dict = {}
            for key in ("name", "tool", "action_type", "status", "tool_call_id"):
                if key in it:
                    entry[key] = it[key]
            if "summary" in it:
                entry["summary"] = it["summary"]
            uncapped.append(entry)

        dropped_n = max(0, len(uncapped) - self.MAX_TOOL_RESULTS)
        kept = uncapped[: self.MAX_TOOL_RESULTS]
        body_truncated_chars = 0
        capped: list[dict] = []
        for entry in kept:
            new = dict(entry)
            if "summary" in new:
                compressed, saved = self._compress_summary(new["summary"])
                new["summary"] = compressed
                body_truncated_chars += saved
            capped.append(new)
        return (
            capped,
            uncapped,
            {
                "entries": dropped_n,
                "chars": body_truncated_chars,
            },
        )

    def _normalize_claimable(
        self,
        items,
    ) -> tuple[list[dict], list[dict], dict]:
        uncapped = [dict(i) for i in items if isinstance(i, dict)]
        dropped_n = max(0, len(uncapped) - self.MAX_CLAIMABLE)
        # §3.2 — drop OLDEST first, keep most recent. Caller emits
        # oldest→newest, so preserve the tail.
        kept = uncapped[-self.MAX_CLAIMABLE :] if uncapped else []
        truncated_chars = 0
        capped: list[dict] = []
        for it in kept:
            entry = dict(it)
            if "text" in entry and isinstance(entry["text"], str):
                if len(entry["text"]) > self.MAX_CLAIMABLE_ENTRY_CHARS:
                    truncated_chars += len(entry["text"]) - self.MAX_CLAIMABLE_ENTRY_CHARS
                    entry["text"] = _truncate(
                        entry["text"],
                        self.MAX_CLAIMABLE_ENTRY_CHARS,
                    )
            capped.append(entry)
        return (
            capped,
            uncapped,
            {
                "entries": dropped_n,
                "chars": truncated_chars,
            },
        )

    def _normalize_forbidden(
        self,
        items,
    ) -> tuple[list[dict], list[dict], dict]:
        uncapped = [dict(i) for i in items if isinstance(i, dict)]
        dropped_n = max(0, len(uncapped) - self.MAX_FORBIDDEN)
        kept = uncapped[: self.MAX_FORBIDDEN]
        truncated_chars = 0
        capped: list[dict] = []
        for it in kept:
            entry = dict(it)
            for field in ("text", "topic", "reason"):
                v = entry.get(field)
                if isinstance(v, str) and len(v) > self.MAX_FORBIDDEN_ENTRY_CHARS:
                    truncated_chars += len(v) - self.MAX_FORBIDDEN_ENTRY_CHARS
                    entry[field] = _truncate(
                        v,
                        self.MAX_FORBIDDEN_ENTRY_CHARS,
                    )
            capped.append(entry)
        return (
            capped,
            uncapped,
            {
                "entries": dropped_n,
                "chars": truncated_chars,
            },
        )

    def _normalize_signals(
        self,
        items,
    ) -> tuple[list[str], list[str], dict]:
        # Uncapped: dedup-only (no count/per-entry caps). Capped also
        # dedups (the operating-envelope shape) — drops counted are
        # the increment from cap enforcement, not from dedup.
        seen_un: set[str] = set()
        uncapped: list[str] = []
        for v in items or []:
            if not isinstance(v, str) or v in seen_un:
                continue
            seen_un.add(v)
            uncapped.append(v)

        seen: set[str] = set()
        capped: list[str] = []
        dropped_n = 0
        truncated_chars = 0
        for v in uncapped:
            t = v
            if len(t) > self.MAX_SIGNAL_ENTRY_CHARS:
                truncated_chars += len(t) - self.MAX_SIGNAL_ENTRY_CHARS
                t = _truncate(t, self.MAX_SIGNAL_ENTRY_CHARS)
            if t in seen:
                # post-truncation collision (rare): treat as a drop.
                dropped_n += 1
                continue
            if len(capped) >= self.MAX_SIGNALS:
                dropped_n += 1
                continue
            seen.add(t)
            capped.append(t)
        return (
            capped,
            uncapped,
            {
                "entries": dropped_n,
                "chars": truncated_chars,
            },
        )

    # ── §3 total-cap truncation order ──────────────────────────────
    def _apply_total_cap_order(
        self,
        env: dict,
        *,
        measure,
        char_cap: int,
        token_cap: int,
        turn_id,
    ) -> dict:
        """§3: drop bulk first. tool_result body bytes → claimable
        entries → self_history entries → preserve forbidden + signals."""
        before = measure(env)

        # Step 1: zero out tool_result bodies (keep name+status).
        if measure(env) > char_cap and env.get("tool_results"):
            stripped = []
            saved = 0
            for tr in env["tool_results"]:
                new = {k: v for k, v in tr.items() if k != "summary"}
                saved += len(str(tr.get("summary", "")))
                stripped.append(new)
            env["tool_results"] = stripped
            self._emit_truncation(
                section="tool_results",
                truncation_kind="total_cap",
                dropped_entries=0,
                dropped_chars=saved,
                envelope_chars_before=before,
                envelope_chars_after=measure(env),
                char_cap=char_cap,
                token_cap=token_cap,
                cap_hit="total",
                turn_id=turn_id,
            )

        # Step 2: drop claimable oldest-first until under cap.
        while measure(env) > char_cap and env.get("claimable"):
            dropped = env["claimable"].pop(0)
            self._emit_truncation(
                section="claimable",
                truncation_kind="total_cap",
                dropped_entries=1,
                dropped_chars=len(json.dumps(dropped, ensure_ascii=False)),
                envelope_chars_before=before,
                envelope_chars_after=measure(env),
                char_cap=char_cap,
                token_cap=token_cap,
                cap_hit="total",
                turn_id=turn_id,
            )

        # Step 3: drop self_history oldest-first.
        while measure(env) > char_cap and env.get("self_history"):
            dropped = env["self_history"].pop()  # oldest = end (DESC order)
            self._emit_truncation(
                section="self_history",
                truncation_kind="total_cap",
                dropped_entries=1,
                dropped_chars=len(json.dumps(dropped, ensure_ascii=False)),
                envelope_chars_before=before,
                envelope_chars_after=measure(env),
                char_cap=char_cap,
                token_cap=token_cap,
                cap_hit="total",
                turn_id=turn_id,
            )

        return env

    # ── §3a minimal-envelope fallback ──────────────────────────────
    def _minimal_fallback(
        self,
        env: dict,
        *,
        measure,
        char_cap: int,
        token_cap: int,
        turn_id,
        before_chars: int,
    ) -> dict:
        # Tool results: status-only, MAX_FALLBACK_TOOLS.
        tools_min = []
        for tr in env.get("tool_results", [])[: self.MAX_FALLBACK_TOOLS]:
            row = {}
            if "name" in tr:
                row["name"] = tr["name"]
            if "status" in tr:
                row["status"] = tr["status"]
            tools_min.append(row)

        forbidden_min = env.get("forbidden", [])[: self.MAX_FALLBACK_FORBIDDEN]

        # Combined signals limit.
        sp_chars = 0
        sa_chars = 0
        sp_min: list[str] = []
        sa_min: list[str] = []
        budget = self.MAX_FALLBACK_SIGNALS_CHARS
        for s in env.get("signals_present", []):
            cost = len(s)
            if sp_chars + sa_chars + cost > budget:
                break
            sp_min.append(s)
            sp_chars += cost
        for s in env.get("signals_absent", []):
            cost = len(s)
            if sp_chars + sa_chars + cost > budget:
                break
            sa_min.append(s)
            sa_chars += cost

        minimal: dict = {
            "schema_version": ENVELOPE_SCHEMA_VERSION,
            "tool_results": tools_min,
            "claimable": [],
            "forbidden": forbidden_min,
            "self_history": [],
            "signals_present": sp_min,
            "signals_absent": sa_min,
            "_truncated": True,
            "_truncation_reason": "preserved-sections exceeded cap",
        }
        # If even the minimal shape exceeds char_cap (extreme override
        # like BUDGET_TOKENS=10, or char_cap=0), emit unrenderable
        # shape per §3a. char_cap=0 is included intentionally: the
        # earlier `> 0` short-circuit was a bug — zero cap means
        # nothing fits, which IS the unrenderable case.
        if measure(minimal) > char_cap:
            minimal = {
                "schema_version": ENVELOPE_SCHEMA_VERSION,
                "tool_results": [],
                "claimable": [],
                "forbidden": [],
                "self_history": [],
                "signals_present": [],
                "signals_absent": [],
                "_truncated": True,
                "_truncation_reason": "envelope unrenderable",
            }
            _log.error(
                "maez.envelope: configured char_cap=%d below minimal "
                "fallback floor — emitting unrenderable envelope",
                char_cap,
            )

        after_chars = measure(minimal)
        self._emit_truncation(
            section="envelope",
            truncation_kind="minimal_fallback",
            dropped_entries=-1,  # entry count not meaningful here
            # Clamp to 0: minimal envelope can be larger than the
            # post-§3 env when defaults add back fields, but reporting
            # negative drops is semantically wrong.
            dropped_chars=max(0, before_chars - after_chars),
            envelope_chars_before=before_chars,
            envelope_chars_after=after_chars,
            char_cap=char_cap,
            token_cap=token_cap,
            cap_hit="minimal_fallback",
            turn_id=turn_id,
        )
        return minimal

    # ── self_history population (best-effort, ledger lookback) ─────
    def _populate_self_history(
        self,
        db_path: str | None,
        *,
        limit: int,
        tenant_id: str,
        recall_gestation: str = "user",
    ) -> list[dict]:
        if db_path is None or limit <= 0:
            return []
        if not _has_turns_table(db_path):
            return []
        try:
            rows = _rt.recent_turns_by_kind(
                db_path,
                kinds=list(_es.SELF_HISTORY_KINDS),
                limit=limit,
                tenant_id=tenant_id,
                recall_gestation=recall_gestation,
                audit_path="envelope_builder.self_history",
                would_have_consumed_surface="evidence_envelope.self_history",
            )
        except Exception as exc:
            # Best-effort: ledger unreachable / locked / schema drift
            # produces an empty self_history rather than blocking
            # generation. Pre-2026-05-07 this swallowed the exception
            # silently — operators couldn't tell self-history
            # population was failing. Debug-log the cause; behavior
            # unchanged (still returns []).
            _log.debug(
                "self_history population skipped (ledger lookup failed for db_path=%r): %s",
                db_path,
                exc,
            )
            return []
        out: list[dict] = []
        for row in rows:
            entry = {
                "turn_id": row["turn_id"],
                "timestamp": row["timestamp"],
                "kind": row["turn_kind"],
                "utterance_summary": _truncate(
                    row["raw_text"] or "",
                    self.MAX_SELF_HISTORY_SUMMARY_CHARS,
                ),
            }
            # Gestation Boundary slice (2026-05-08): forward the
            # lifecycle_stage so grounding_judge._build_judge_prompt
            # can label pre-birth utterances when surfaced. Defensive
            # default 'gestation' on missing column — pre-migration
            # rows or legacy DBs are treated as pre-birth.
            stage = row.get("lifecycle_stage")
            entry["lifecycle_stage"] = stage if stage else "gestation"
            out.append(entry)
        return out

    # ── helpers ────────────────────────────────────────────────────
    @staticmethod
    def _envelope_chars(env: dict) -> int:
        # Stable, deterministic measure: canonical JSON length.
        # Excludes the envelope_chars_final stamp itself.
        if "envelope_chars_final" in env:
            env = {k: v for k, v in env.items() if k != "envelope_chars_final"}
        return len(json.dumps(env, sort_keys=True, ensure_ascii=False))

    def _emit_truncation(
        self,
        *,
        section,
        truncation_kind,
        dropped_entries,
        dropped_chars,
        envelope_chars_before,
        envelope_chars_after,
        char_cap,
        token_cap,
        cap_hit,
        turn_id,
    ) -> None:
        toks_before = (
            envelope_chars_before // self.CHARS_PER_TOKEN if envelope_chars_before >= 0 else -1
        )
        toks_after = (
            envelope_chars_after // self.CHARS_PER_TOKEN if envelope_chars_after >= 0 else -1
        )
        extra = {
            "section": section,
            "truncation_kind": truncation_kind,
            "dropped_entries": dropped_entries,
            "dropped_chars": dropped_chars,
            "envelope_chars_before": envelope_chars_before,
            "envelope_chars_after": envelope_chars_after,
            "envelope_tokens_estimated_before": toks_before,
            "envelope_tokens_estimated_after": toks_after,
            "char_cap": char_cap,
            "token_cap": token_cap,
            "cap_hit": cap_hit,
            "turn_id": turn_id or "",
        }
        _log.warning(
            "envelope_truncated section=%s kind=%s dropped_entries=%s "
            "dropped_chars=%s before=%s after=%s cap=%s",
            section,
            truncation_kind,
            dropped_entries,
            dropped_chars,
            envelope_chars_before,
            envelope_chars_after,
            char_cap,
            extra=extra,
        )


# ── module-level free function (compat shim for foundation tests) ──
def build_envelope(
    *,
    ledger_db_path: str | None,
    signals_present: Iterable[str],
    signals_absent: Iterable[str],
    tool_results: Iterable[dict],
    claimable: Iterable[dict] | None = None,
    forbidden: Iterable[dict] | None = None,
    self_history_limit: int = DEFAULT_SELF_HISTORY_LIMIT,
    tenant_id: str = "owner",
    turn_id: str | None = None,
    token_cap: int | None = None,
    char_cap: int | None = None,
    recall_gestation: str = "user",
    self_events: Iterable[_sc.SelfEvent | Mapping] | None = None,
    apertures: Iterable[_sc.ApertureCoverage] | None = None,
) -> dict | None:
    """Convenience wrapper around :class:`BoundedEnvelopeBuilder`.

    Returns ``None`` when ``MAEZ_EVIDENCE_ENVELOPE_DISABLED=1`` per
    memo §7. See :meth:`BoundedEnvelopeBuilder.build`.

    ``recall_gestation`` defaults to ``"user"`` (gestation rows
    downweight behind lived rows in self_history). Dev/operator paths
    that explicitly want full pre-birth diary access pass
    ``recall_gestation="full"`` per the gestation slice memo §4.
    """
    builder = BoundedEnvelopeBuilder()
    return builder.build(
        ledger_db_path=ledger_db_path,
        signals_present=signals_present,
        signals_absent=signals_absent,
        tool_results=tool_results,
        claimable=claimable,
        forbidden=forbidden,
        self_history_limit=self_history_limit,
        tenant_id=tenant_id,
        turn_id=turn_id,
        token_cap=token_cap,
        char_cap=char_cap,
        recall_gestation=recall_gestation,
        self_events=self_events,
        apertures=apertures,
    )
