# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The Life read model — "what happened?" composed from existing receipts.

Slice 2 of the accepted cockpit-legibility direction (2026-09-05).

WHAT THIS IS. A read-only fold of append-only sources that already exist
(turn traces, Formation / Recognition / Delivery receipts, inference
passes, proactive-speech decisions, dream inputs, cockpit receipts,
runtime boundaries, the daemon log's heartbeat lines) into typed,
time-ordered events. Every event carries a standing mark:

    witnessed   a record exists and this module read it
    derived     computed from witnessed records by a rule stated in the row
    unknown     the instrument that would know is absent or says so

WHAT THIS IS NOT. It is not a store, it writes nothing, it never opens a
file for writing, and it never carries content: candidate text, drafts,
private thoughts and memory bodies are stripped before a record reaches
the payload. Plain sentences name outcomes verbatim from the record and
add no causal story — "Delivery: unresolved_candidate · revision_standing:
unknown" says what was recorded, not why.

The only derived row is content-neutral by owner ruling: "no events
recorded in the checked sources", emitted only where heartbeats were
witnessed across the gap, and it names the sources it checked. Absence of
receipts is not absence of attempts (dedup and interception exist).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

KIND = "cockpit_v3_life"

STANDING_WITNESSED = "witnessed"
STANDING_DERIVED = "derived"
STANDING_UNKNOWN = "unknown"

STANDING_LEGEND = {
    STANDING_WITNESSED: "a record exists and the cockpit read it",
    STANDING_DERIVED: "computed from witnessed records by the rule stated in the row",
    STANDING_UNKNOWN: "the instrument that would know is absent or reports unknown",
}

QUIET_SUMMARY = "no events recorded in the checked sources"
QUIET_RULE = (
    "emitted only for a gap between two recorded events in which heartbeat "
    "lines were witnessed and no row exists in any checked source; "
    "absence of receipts is not absence of attempts"
)

# Keys whose values are content (speech, thoughts, drafts, memory bodies).
# Stripped recursively from every record before it reaches the payload.
_CONTENT_KEYS = frozenset({
    "text", "content", "draft_text", "final_text", "user_text",
    "final_text_excerpt", "thought", "reply", "note", "body", "message",
    "members", "segments", "local_human", "derived_omitted_sentences",
    "context_aperture", "candidate", "output_summary",
})
_MAX_STR = 200
_MAX_LIST = 20

_HEARTBEAT_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[INFO\] Cycle (\d+): HEARTBEAT_OK"
    r"(?:\s*[—-]\s*(.*))?\s*$"
)

# Inference-pass producers that belong to an owner turn are already told by
# the turn's trace; listing them again would double-count the same moment.
_OWNER_TURN_PURPOSES = frozenset({"owner_reply", "owner_recall"})


@dataclass(frozen=True)
class CockpitLifePaths:
    logs_dir: Path
    memory_dir: Path

    @classmethod
    def defaults(cls) -> "CockpitLifePaths":
        from core.infra import paths

        return cls(logs_dir=paths.logs_dir(), memory_dir=paths.memory_dir())

    # logs/
    @property
    def traces_dir(self) -> Path:
        return self.logs_dir / "traces"

    def log(self, name: str) -> Path:
        return self.logs_dir / name

    # memory/
    @property
    def runtime_boundaries(self) -> Path:
        return self.memory_dir / "runtime_boundaries.jsonl"


# The checked sources. Names are stable ids the UI and the derived row use.
_LOG_SOURCES = {
    "interpretation_candidates": "interpretation_candidates.jsonl",
    "pre_planner_recognition": "pre_planner_recognition.jsonl",
    "candidate_delivery": "candidate_delivery.jsonl",
    "inference_passes": "inference_passes.jsonl",
    "proactive_speech_transitions": "proactive_speech_transitions.jsonl",
    "dream_input_ancestry": "dream_input_ancestry.jsonl",
    "cockpit_approval_receipts": "cockpit_approval_receipts.jsonl",
    "cockpit_write_receipts": "cockpit_write_receipts.jsonl",
    "cockpit_restart_receipts": "cockpit_restart_receipts.jsonl",
    "consent_receipts": "consent_receipts.jsonl",
    "valence_telemetry": "valence_telemetry.jsonl",
    "subscribed_body": "subscribed_body.jsonl",
    "maez_log": "maez.log",
}
SOURCE_NAMES = ("traces", *_LOG_SOURCES.keys(), "runtime_boundaries")


# ── low-level, read-only ───────────────────────────────────────────────────


def _tail_bytes(path: Path, max_bytes: int) -> tuple[str, bool]:
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        start = max(0, size - max_bytes)
        fh.seek(start)
        data = fh.read().decode("utf-8", errors="replace")
    truncated = start > 0
    if truncated:
        # drop the partial first line
        data = data.split("\n", 1)[1] if "\n" in data else ""
    return data, truncated


def _read_jsonl(path: Path, *, max_bytes: int) -> tuple[list[dict], dict]:
    if not path.exists():
        return [], {"status": "absent", "path": str(path)}
    try:
        text, truncated = _tail_bytes(path, max_bytes)
    except Exception as exc:  # unreadable, permissions, etc.
        return [], {"status": "unreadable", "path": str(path), "error": exc.__class__.__name__}
    rows: list[dict] = []
    skipped = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            skipped += 1
            continue
        if isinstance(obj, dict):
            rows.append(obj)
        else:
            skipped += 1
    return rows, {
        "status": "ok",
        "path": str(path),
        "rows_read": len(rows),
        "rows_skipped": skipped,
        "tail_truncated": truncated,
    }


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _iso_local(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).isoformat(timespec="seconds")


def _strip(value: Any, depth: int = 0) -> Any:
    """Content-free projection of a record. Never raises."""
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k) in _CONTENT_KEYS or str(k).endswith("_text"):
                continue
            out[str(k)] = _strip(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_strip(v, depth + 1) for v in value[:_MAX_LIST]] + (
            [f"… {len(value) - _MAX_LIST} more"] if len(value) > _MAX_LIST else []
        )
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + "…"
    return value


def _rel(paths: CockpitLifePaths, path: Path) -> str:
    try:
        return "logs/" + str(path.relative_to(paths.logs_dir))
    except ValueError:
        pass
    try:
        return "memory/" + str(path.relative_to(paths.memory_dir))
    except ValueError:
        return str(path)


def _event(
    *,
    at: datetime,
    tz: ZoneInfo,
    kind: str,
    summary: str,
    detail: str,
    source: str,
    record_ref: Mapping[str, Any],
    record: Any,
    standing: str = STANDING_WITNESSED,
    time_basis: str = "record",
) -> dict:
    ref = {k: v for k, v in record_ref.items() if v not in (None, "")}
    ref_key = ":".join(f"{k}={v}" for k, v in sorted(ref.items())) or "row"
    return {
        "id": f"{source}#{ref_key}",
        "at": _iso(at),
        "at_local": _iso_local(at, tz),
        "kind": kind,
        "summary": summary,
        "detail": detail,
        "standing": standing,
        "source": source,
        "record_ref": ref,
        "record": _strip(record),
        "time_basis": time_basis,
    }


def _seconds(ms: Any) -> str:
    try:
        return f"{float(ms) / 1000:.1f} s"
    except (TypeError, ValueError):
        return "duration not recorded"


def _surface_short(surface: Any) -> str:
    s = str(surface or "unknown surface")
    return s[:-8] if s.endswith("_surface") else s


# ── per-source folds ───────────────────────────────────────────────────────


def _trace_files(paths: CockpitLifePaths, since: datetime) -> list[Path]:
    d = paths.traces_dir
    if not d.is_dir():
        return []
    cutoff = (since - timedelta(days=1)).strftime("%Y-%m-%d")
    files = []
    for p in sorted(d.glob("*.jsonl")):
        if p.stem >= cutoff:
            files.append(p)
    return files


def _fold_traces(paths, since, until, tz, max_bytes, sources, events, index):
    files = _trace_files(paths, since)
    if not files:
        sources["traces"] = {"status": "absent", "path": str(paths.traces_dir)}
        return
    read = 0
    skipped = 0
    statuses = []
    for f in files:
        rows, st = _read_jsonl(f, max_bytes=max_bytes)
        statuses.append(st["status"])
        read += st.get("rows_read", 0)
        skipped += st.get("rows_skipped", 0)
        src = _rel(paths, f)
        for t in rows:
            at = _parse_iso(t.get("created_at"))
            tid = str(t.get("trace_id") or "")
            if at is None:
                skipped += 1
                continue
            if tid:
                index[tid] = at
            if not (since <= at <= until):
                continue
            surface = _surface_short(t.get("surface"))
            ref = {"trace_id": tid}
            user_text = t.get("user_text")
            if isinstance(user_text, str) and user_text.strip():
                events.append(_event(
                    at=at, tz=tz, kind="you", summary="you messaged Maez",
                    detail=f"{surface} · {len(user_text)} chars",
                    source=src, record_ref=ref,
                    record={"trace_id": tid, "surface": t.get("surface"), "created_at": t.get("created_at")},
                ))
            state = str(t.get("terminal_state") or "")
            kind = "reply"
            standing = STANDING_WITNESSED
            if state == "replied":
                summary = "reply generated"
            elif state == "errored":
                summary, kind = "reply errored", "error"
            elif state == "timed_out":
                summary, kind = "reply timed out", "error"
            elif state == "denied":
                summary = "reply denied"
            elif state.startswith("s4_intercept"):
                summary = f"reply held by the clinical boundary ({state})"
            elif not state:
                summary, standing = "reply state not recorded", STANDING_UNKNOWN
            else:
                summary = f"reply ended: {state}"
            audit = t.get("audit") if isinstance(t.get("audit"), dict) else {}
            if audit.get("ran") is False:
                audit_word = "audit not run"
            elif audit.get("changed_output"):
                audit_word = "audit rewrote output"
            else:
                audit_word = "audit unchanged"
            tools = t.get("tool_calls") if isinstance(t.get("tool_calls"), list) else []
            parts = [surface, _seconds(t.get("latency_ms")), audit_word, f"{len(tools)} tools"]
            formation = t.get("formation_receipt") if isinstance(t.get("formation_receipt"), dict) else {}
            if formation.get("outcome"):
                parts.append(f"formation: {formation.get('outcome')}")
            if t.get("error"):
                parts.append(f"error: {str(t.get('error'))[:120]}")
            events.append(_event(
                at=at, tz=tz, kind=kind, summary=summary, detail=" · ".join(parts),
                source=src, record_ref=ref, record=t, standing=standing,
            ))
    sources["traces"] = {
        "status": "ok" if all(s == "ok" for s in statuses) else "partial",
        "path": str(paths.traces_dir),
        "files": [p.name for p in files],
        "rows_read": read,
        "rows_skipped": skipped,
    }


def _joined_time(row_time, trace_id, index):
    """A record's own time, else its trace's time, else None."""
    if row_time is not None:
        return row_time, "record"
    at = index.get(str(trace_id or ""))
    if at is not None:
        return at, "joined:traces.created_at"
    return None, None


def _standing_for(basis: str | None) -> str:
    """A row placed on its own recorded time is witnessed; a row whose time was
    borrowed from another record through a join is a derivation (owner ruling
    2026-09-05: joins render Derived, never Witnessed)."""
    return STANDING_WITNESSED if basis == "record" else STANDING_DERIVED


def _fold_formation(rows, src, since, until, tz, events, index, untimed):
    for r in rows:
        if r.get("record") == "formation_epoch":
            at = _parse_iso(r.get("armed_at"))
            if at is None:
                untimed[src] = untimed.get(src, 0) + 1
                continue
            if since <= at <= until:
                events.append(_event(
                    at=at, tz=tz, kind="formation", summary="Formation epoch stamped",
                    detail="non-cognitive audit boundary; only sources finalized after it may form",
                    source=src, record_ref={"record": "formation_epoch"}, record=r,
                ))
            continue
        outcome = str(r.get("outcome") or "")
        at, basis = _joined_time(_parse_iso(r.get("nominated_at")), r.get("source_artifact_id"), index)
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        detail_field = r.get("detail")
        if outcome == "nominated_none":
            summary = "Formation returned NONE"
        elif outcome == "candidate_created":
            summary = "Formation: candidate formed"
        elif outcome == "ineligible_source":
            summary = f"Formation: source ineligible ({detail_field or 'reason not recorded'})"
        else:
            summary = f"Formation: {outcome or 'outcome not recorded'}"
        parts = [f"source {str(r.get('source_artifact_id') or '?')[:12]}"]
        if r.get("candidate_id"):
            parts.append(f"candidate {r.get('candidate_id')}")
        if r.get("candidacy_mechanism"):
            parts.append(str(r.get("candidacy_mechanism")))
        events.append(_event(
            at=at, tz=tz, kind="formation", summary=summary, detail=" · ".join(parts),
            source=src, record_ref={"source_artifact_id": r.get("source_artifact_id"),
                                    "candidate_id": r.get("candidate_id"), "outcome": outcome},
            record=r, time_basis=basis, standing=_standing_for(basis),
        ))


def _fold_recognition(rows, src, since, until, tz, events, index, untimed, percept_index=None):
    for r in rows:
        at, basis = _joined_time(_parse_iso(r.get("recorded_at")), r.get("percept_trace_id"), index)
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if percept_index is not None and r.get("percept_trace_id"):
            # recognition rows time the same percept's delivery rows, whose id is a
            # Telegram update id, not a trace id (live finding 2026-09-05). Every
            # distinct time is kept so two times can be recognised as ambiguity.
            percept_index.setdefault(str(r.get("percept_trace_id")), set()).add(at)
        if not (since <= at <= until):
            continue
        noms = r.get("nominations") if isinstance(r.get("nominations"), list) else []
        count = r.get("candidate_count")
        if r.get("selection_refused"):
            summary = "recognition: selection refused"
            detail = str(r.get("selection_refused"))[:160]
        elif noms:
            n = len(noms)
            summary = f"candidate recognized ({n} nomination{'s' if n != 1 else ''} of {count})"
            detail = f"coverage {r.get('coverage', 'not recorded')} · recognizer {r.get('recognizer', '?')}"
        else:
            summary = "recognition ran: no nomination"
            detail = f"{count} candidates · coverage {r.get('coverage', 'not recorded')}"
        events.append(_event(
            at=at, tz=tz, kind="recognition", summary=summary, detail=detail, source=src,
            record_ref={"percept_trace_id": r.get("percept_trace_id"), "recorded_at": r.get("recorded_at")},
            record=r, time_basis=basis, standing=_standing_for(basis),
        ))


def _fold_delivery(rows, src, since, until, tz, events, index, untimed, percept_index=None, ambiguous=None):
    for r in rows:
        at, basis = _joined_time(None, r.get("percept_trace_id"), index)
        if at is None and percept_index:
            times = percept_index.get(str(r.get("percept_trace_id") or ""), set())
            if len(times) == 1:
                at = next(iter(times))
                basis = "joined:pre_planner_recognition.recorded_at"
            elif len(times) > 1:
                # two recognition times for one percept: no nearest-match guessing
                if ambiguous is not None:
                    ambiguous[src] = ambiguous.get(src, 0) + 1
                continue
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        outcome = str(r.get("outcome") or "outcome not recorded")
        summary = f"Delivery: {outcome}"
        if "revision_standing" in r:
            summary += f" · revision_standing: {r.get('revision_standing')}"
        parts = [f"stage {r.get('stage', '?')}", f"artifact {str(r.get('nominated_artifact_id') or '?')[:12]}"]
        if "still_current" in r:
            parts.append(f"still_current: {r.get('still_current')}")
        if "may_be_causal_root" in r:
            parts.append(f"may_be_causal_root: {r.get('may_be_causal_root')}")
        events.append(_event(
            at=at, tz=tz, kind="delivery", summary=summary, detail=" · ".join(parts), source=src,
            record_ref={"percept_trace_id": r.get("percept_trace_id"),
                        "nominated_artifact_id": r.get("nominated_artifact_id"), "outcome": outcome},
            record=r, time_basis=basis, standing=_standing_for(basis),
        ))


def _fold_inference_passes(rows, src, since, until, tz, events, untimed, skipped_owner):
    for r in rows:
        at = _parse_iso(r.get("started_at_wall"))
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        producer = str(r.get("producer_id") or "")
        purpose = str(r.get("purpose") or "")
        if purpose in _OWNER_TURN_PURPOSES:
            skipped_owner[0] += 1
            continue
        served = r.get("model_served") or "not recorded"
        requested = r.get("model_requested") or "not recorded"
        detail = (f"producer {producer or 'not recorded'} · purpose {purpose or 'not recorded'} · "
                  f"server-reported {served} · requested {requested}")
        if producer == "dream_state.dream_cycle":
            kind, summary = "dream", "dream cycle: reasoning pass ran"
        elif producer == "daemon.proactive_opinion":
            kind, summary = "cycle", "proactive opinion: rewrite pass ran"
        elif producer == "daemon.journal_entry":
            kind, summary = "cycle", "journal entry: reasoning pass ran"
        else:
            kind, summary = "cycle", "autonomous cycle: reasoning pass ran"
        events.append(_event(
            at=at, tz=tz, kind=kind, summary=summary, detail=detail, source=src,
            record_ref={"pass_id": r.get("pass_id")}, record=r,
        ))


def _fold_heartbeats(path: Path, src, since, until, tz, max_bytes, events) -> dict:
    if not path.exists():
        return {"status": "absent", "path": str(path)}
    try:
        text, truncated = _tail_bytes(path, max_bytes)
    except Exception as exc:
        return {"status": "unreadable", "path": str(path), "error": exc.__class__.__name__}
    matched = 0
    for line in text.splitlines():
        m = _HEARTBEAT_RE.match(line.strip())
        if not m:
            continue
        try:
            local = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
        except ValueError:
            continue
        at = local.astimezone(timezone.utc)
        if not (since <= at <= until):
            continue
        matched += 1
        cycle = int(m.group(2))
        suffix = (m.group(3) or "").strip()
        events.append(_event(
            at=at, tz=tz, kind="cycle", summary="autonomous cycle: no reasoning pass ran",
            detail=suffix or "heartbeat only", source=src,
            record_ref={"cycle": cycle}, record={"cycle": cycle, "line": line.strip()[:200]},
            time_basis="log_line_local",
        ))
    return {"status": "ok", "path": str(path), "heartbeat_lines": matched, "tail_truncated": truncated}


def _fold_proactive(rows, src, since, until, tz, events, untimed):
    for r in rows:
        clock = r.get("clock_fact") if isinstance(r.get("clock_fact"), dict) else {}
        at = _parse_iso(clock.get("observed_at_utc"))
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        decision = str(r.get("decision") or "")
        if decision == "nothing":
            summary = "decided not to speak"
        elif decision == "speak":
            summary = "spoke proactively"
        else:
            summary = f"proactive decision: {decision or 'not recorded'}"
        detail = (f"cycle {r.get('cycle', '?')} · delivery {r.get('delivery_state', 'not recorded')}"
                  f" · {r.get('delivery_reason', '')}").rstrip(" ·")
        events.append(_event(
            at=at, tz=tz, kind="speech", summary=summary, detail=detail, source=src,
            record_ref={"cycle": r.get("cycle"), "candidate_id": r.get("candidate_id")}, record=r,
        ))


def _fold_dreams(rows, src, since, until, tz, events, untimed):
    for r in rows:
        at = _parse_iso(r.get("generation_time"))
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        events.append(_event(
            at=at, tz=tz, kind="dream", summary="dream input assembled",
            detail=(f"proposal {r.get('proposal_id', '?')} · {r.get('input_member_count', '?')} members · "
                    f"server-reported {r.get('model_served', 'not recorded')}"),
            source=src, record_ref={"proposal_id": r.get("proposal_id")}, record=r,
        ))


def _fold_receipts(rows, src, since, until, tz, events, untimed, *, family: str):
    for r in rows:
        at = _parse_iso(r.get("at"))
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        if family == "approval":
            summary = f"approval decision '{r.get('decision', '?')}' → {r.get('outcome', 'outcome not recorded')}"
            detail = (f"tier {r.get('tier', '?')} · card status {r.get('final_card_status', 'not recorded')}"
                      f" · request {str(r.get('request_id') or r.get('card_id') or '?')[:16]}")
            ref = {"receipt_id": r.get("receipt_id")}
        elif family == "flag_write":
            summary = f"flag written from the cockpit: {r.get('flag', '?')}={r.get('value', '?')}"
            detail = f"tier {r.get('tier', '?')} · {r.get('confirmation_kind', '?')} confirmation · takes effect after restart"
            ref = {"receipt_id": r.get("receipt_id")}
        else:  # restart
            summary = f"service restart from the cockpit: {r.get('service', '?')} → {r.get('status', '?')}"
            detail = f"pid {r.get('pre_pid', '?')} → {r.get('post_pid', '?')} · {r.get('active_state', '?')}"
            ref = {"receipt_id": r.get("receipt_id")}
        events.append(_event(at=at, tz=tz, kind="action", summary=summary, detail=detail,
                             source=src, record_ref=ref, record=r))


def _fold_boundaries(rows, src, since, until, tz, events, untimed):
    for r in rows:
        ev = str(r.get("event") or "")
        if ev == "instance_start":
            at = _parse_iso(r.get("started_at"))
            summary = "Maez started"
            parts = [f"instance {str(r.get('instance_id') or '?')[:12]}"]
            if r.get("continuity_break"):
                if r.get("shutdown_time_known") and r.get("offline_seconds_exact") is not None:
                    parts.append(f"previous instance stopped cleanly · offline {int(r['offline_seconds_exact'])} s (exact)")
                elif r.get("offline_seconds_upper_bound") is not None:
                    parts.append(f"offline at most {int(r['offline_seconds_upper_bound'])} s (stop time unknown)")
                else:
                    parts.append("offline duration unknown")
            else:
                parts.append("first observed instance")
            detail = " · ".join(parts)
        elif ev == "clean_shutdown":
            at = _parse_iso(r.get("at"))
            summary = "Maez stopped (clean shutdown)"
            detail = f"instance {str(r.get('instance_id') or '?')[:12]}"
        elif ev == "lifecycle_boundary_invalidated":
            at = _parse_iso(r.get("recorded_at"))
            summary = "runtime boundary record invalidated"
            detail = str(r.get("correction_reason") or "reason not recorded")[:160]
        else:
            at = _parse_iso(r.get("at") or r.get("started_at") or r.get("recorded_at"))
            summary = f"runtime boundary: {ev or 'event not recorded'}"
            detail = ""
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        events.append(_event(at=at, tz=tz, kind="body", summary=summary, detail=detail, source=src,
                             record_ref={"event": ev, "instance_id": r.get("instance_id")}, record=r))


def _fold_valence(rows, src, since, until, tz, events, untimed):
    for r in rows:
        at = _parse_iso(r.get("ts"))
        if at is None:
            untimed[src] = untimed.get(src, 0) + 1
            continue
        if not (since <= at <= until):
            continue
        sign = str(r.get("sign") or "")
        magnitude = str(r.get("magnitude") or "")
        if sign in ("", "neutral") or magnitude in ("", "none"):
            continue  # the calm baseline is not an event
        events.append(_event(
            at=at, tz=tz, kind="body", summary=f"felt-state reading: {sign} ({magnitude})",
            detail=f"provenance {r.get('provenance', 'not recorded')}", source=src,
            record_ref={"ts": r.get("ts")}, record=r,
        ))


# ── derived rows ───────────────────────────────────────────────────────────


def _is_heartbeat(e: dict) -> bool:
    return e["kind"] == "cycle" and e.get("time_basis") == "log_line_local"


def _derive_quiet(events: list[dict], *, tz, quiet_after_minutes: int, sources: dict) -> list[dict]:
    if quiet_after_minutes <= 0:
        return []
    ordered = sorted(events, key=lambda e: e["at"])
    anchors = [e for e in ordered if not _is_heartbeat(e)]
    heartbeats = [e for e in ordered if _is_heartbeat(e)]
    checked = list(SOURCE_NAMES)
    unknown = [n for n in checked if sources.get(n, {}).get("status") != "ok"]
    out = []
    for a, b in zip(anchors, anchors[1:], strict=False):
        ta = _parse_iso(a["at"])
        tb = _parse_iso(b["at"])
        if ta is None or tb is None:
            continue
        gap_min = (tb - ta).total_seconds() / 60
        if gap_min < quiet_after_minutes:
            continue
        inside = [h for h in heartbeats if ta <= _parse_iso(h["at"]) <= tb]
        if not inside:
            continue  # no witness that the organism ran across the gap
        record = {
            "from": _iso(ta), "to": _iso(tb), "gap_minutes": round(gap_min, 1),
            "heartbeats_witnessed": len(inside),
            "sources_checked": checked, "sources_unknown": unknown,
            "rule": QUIET_RULE,
        }
        out.append({
            "id": f"derived#{_iso(ta)}",
            "at": _iso(ta), "at_local": _iso_local(ta, tz),
            "kind": "derived", "summary": QUIET_SUMMARY,
            "detail": (f"{_iso_local(ta, tz)[11:16]}–{_iso_local(tb, tz)[11:16]} · heartbeat ×{len(inside)}"
                       f" · {len(checked)} sources checked · {len(unknown)} unknown"),
            "standing": STANDING_DERIVED, "source": "derived", "record_ref": {"from": _iso(ta)},
            "record": record, "time_basis": "derived",
        })
    return out


def _collapse_heartbeat_runs(events: list[dict], *, tz) -> list[dict]:
    """Consecutive heartbeat lines with nothing recorded between them become ONE
    witnessed row carrying the count, the cycle range and the verdict counts.

    Representation only: the evidence set is unchanged (every line is counted
    and the range is stated); the drawer shows the aggregate. Live finding
    2026-09-05: 1,378 of 1,575 rows in a day were 30-second heartbeats.
    """
    ordered = sorted(events, key=lambda e: e["at"])
    out: list[dict] = []
    run: list[dict] = []

    def flush():
        if not run:
            return
        if len(run) == 1:
            out.append(run[0])
            return
        first, last = run[0], run[-1]
        cycles = [e["record_ref"].get("cycle") for e in run if isinstance(e["record_ref"].get("cycle"), int)]
        verdicts: dict[str, int] = {}
        for e in run:
            v = e.get("detail") or "heartbeat only"
            verdicts[v] = verdicts.get(v, 0) + 1
        ta, tb = _parse_iso(first["at"]), _parse_iso(last["at"])
        out.append({
            "id": f"{last['source']}#run={first['at']}..{last['at']}",
            "at": last["at"], "at_local": last["at_local"],
            "kind": "cycle",
            "summary": f"autonomous cycles: no reasoning pass ran ×{len(run)}",
            "detail": (f"{_iso_local(ta, tz)[11:16]}–{_iso_local(tb, tz)[11:16]}"
                       f" · cycles {min(cycles) if cycles else '?'}–{max(cycles) if cycles else '?'}"
                       f" · " + ", ".join(f"{k} ×{n}" for k, n in sorted(verdicts.items(), key=lambda kv: -kv[1]))),
            "standing": STANDING_WITNESSED,
            "source": last["source"],
            "record_ref": {"cycle_first": min(cycles) if cycles else None, "cycle_last": max(cycles) if cycles else None},
            "record": {"count": len(run), "first_cycle": min(cycles) if cycles else None,
                       "last_cycle": max(cycles) if cycles else None,
                       "from": first["at"], "to": last["at"], "verdicts": verdicts},
            "time_basis": "log_line_local",
        })

    for e in ordered:
        if _is_heartbeat(e):
            run.append(e)
        else:
            flush()
            run = []
            out.append(e)
    flush()
    return out


# ── public ─────────────────────────────────────────────────────────────────


def build_life(
    paths: CockpitLifePaths | None = None,
    *,
    now: datetime | None = None,
    hours: int = 24,
    tz: ZoneInfo | None = None,
    quiet_after_minutes: int = 30,
    max_bytes: int = 3_000_000,
) -> dict:
    """Compose the timeline for the last ``hours``. Read-only; never raises on a bad row."""
    paths = paths or CockpitLifePaths.defaults()
    if tz is None:
        from core.time.temporal_spine import owner_timezone

        tz = owner_timezone()
    until = (now or datetime.now(timezone.utc)).astimezone(timezone.utc) + timedelta(seconds=60)
    since = until - timedelta(hours=max(1, int(hours))) - timedelta(seconds=60)

    events: list[dict] = []
    sources: dict[str, dict] = {}
    untimed: dict[str, int] = {}
    index: dict[str, datetime] = {}

    _fold_traces(paths, since, until, tz, max_bytes, sources, events, index)

    def _rows(name: str):
        p = paths.log(_LOG_SOURCES[name])
        rows, st = _read_jsonl(p, max_bytes=max_bytes)
        sources[name] = st
        return rows, _rel(paths, p)

    rows, src = _rows("interpretation_candidates")
    _fold_formation(rows, src, since, until, tz, events, index, untimed)
    percept_index: dict[str, set] = {}
    ambiguous: dict[str, int] = {}
    rows, src = _rows("pre_planner_recognition")
    _fold_recognition(rows, src, since, until, tz, events, index, untimed, percept_index)
    rows, src = _rows("candidate_delivery")
    _fold_delivery(rows, src, since, until, tz, events, index, untimed, percept_index, ambiguous)
    rows, src = _rows("inference_passes")
    skipped_owner = [0]
    _fold_inference_passes(rows, src, since, until, tz, events, untimed, skipped_owner)
    if sources["inference_passes"].get("status") == "ok":
        sources["inference_passes"]["owner_turn_passes_told_by_traces"] = skipped_owner[0]
    rows, src = _rows("proactive_speech_transitions")
    _fold_proactive(rows, src, since, until, tz, events, untimed)
    rows, src = _rows("dream_input_ancestry")
    _fold_dreams(rows, src, since, until, tz, events, untimed)
    rows, src = _rows("cockpit_approval_receipts")
    _fold_receipts(rows, src, since, until, tz, events, untimed, family="approval")
    rows, src = _rows("consent_receipts")
    _fold_receipts(rows, src, since, until, tz, events, untimed, family="approval")
    rows, src = _rows("cockpit_write_receipts")
    _fold_receipts(rows, src, since, until, tz, events, untimed, family="flag_write")
    rows, src = _rows("cockpit_restart_receipts")
    _fold_receipts(rows, src, since, until, tz, events, untimed, family="restart")
    rows, src = _rows("valence_telemetry")
    _fold_valence(rows, src, since, until, tz, events, untimed)
    # subscribed body: status only until a durable sink exists on the host
    _, st = _read_jsonl(paths.log(_LOG_SOURCES["subscribed_body"]), max_bytes=max_bytes)
    sources["subscribed_body"] = st
    sources["maez_log"] = _fold_heartbeats(
        paths.log(_LOG_SOURCES["maez_log"]), _rel(paths, paths.log("maez.log")),
        since, until, tz, max_bytes, events,
    )
    rows, st = _read_jsonl(paths.runtime_boundaries, max_bytes=max_bytes)
    sources["runtime_boundaries"] = st
    _fold_boundaries(rows, _rel(paths, paths.runtime_boundaries), since, until, tz, events, untimed)

    derived = _derive_quiet(events, tz=tz, quiet_after_minutes=quiet_after_minutes, sources=sources)
    events = _collapse_heartbeat_runs(events, tz=tz)
    events.extend(derived)
    events.sort(key=lambda e: (e["at"], e["kind"]), reverse=True)

    return {
        "kind": KIND,
        "window": {
            "since": _iso(since + timedelta(seconds=60)),
            "until": _iso(until - timedelta(seconds=60)),
            "hours": int(hours),
            "timezone": str(tz),
        },
        "events": events,
        "sources": sources,
        "untimed_rows": untimed,
        "ambiguous_rows": ambiguous,
        "standing_legend": dict(STANDING_LEGEND),
    }


def summarize_since(life: Mapping[str, Any], *, since: datetime) -> dict:
    """Counts by kind since a moment the OWNER chose (e.g. last time the page was open)."""
    since_utc = since.astimezone(timezone.utc)
    counts: dict[str, int] = {}
    for e in life.get("events", []):
        if e.get("standing") == STANDING_DERIVED:
            continue
        at = _parse_iso(e.get("at"))
        if at is None or at < since_utc:
            continue
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    sources = life.get("sources", {})
    return {
        "since": _iso(since_utc),
        "counts": counts,
        "sources_ok": sorted(n for n, s in sources.items() if s.get("status") == "ok"),
        "sources_unknown": sorted(n for n, s in sources.items() if s.get("status") != "ok"),
    }
