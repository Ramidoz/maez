# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The Reply Inspector read model — one owner turn, keyed by trace_id.

Slice 3 of the accepted cockpit-legibility direction (2026-09-05). Replaces
the log-regex "Why this reply" (latest Telegram turn only) with a view over
the per-turn trace that already exists in ``logs/traces/YYYY-MM-DD.jsonl``,
joined read-only to the Recognition and Delivery receipts for that trace.

Sections, each with a standing mark:

    material   what historical material was available (counts, ids, receipts)
    body       what body signals were available (present / absent per block)
    tools      what tools were used, with the producer's typed exec_state
    written    what was written afterward (named hashes, origin, formation)
    ledger     recorded / unknown

Hash agreement is an OBSERVATION about this turn, never proof. Each hash
names a distinct artifact; a support-gate turn legitimately differs, and
``stored_text_hash`` is deprecated in favour of ``history_stored_text_hash``
(trace_schema; d0433f1). Content never crosses: memory bodies, tool output
and candidate text are replaced by their lengths or digests. The owner's own
message and the reply excerpt the trace already holds for the owner are kept.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from core.cockpit.life import (
    STANDING_DERIVED,
    STANDING_UNKNOWN,
    STANDING_WITNESSED,
    _iso,
    _iso_local,
    _parse_iso,
    _read_jsonl,
    _rel,
    _strip,
    _surface_short,
)

KIND_TURNS = "cockpit_v3_turns"
KIND_TURN = "cockpit_v3_turn"
_EXCERPT = 160

HASHES_NOTE = (
    "each hash names a distinct artifact (final = produced, sent = what the "
    "owner received, history = what history kept); on an ordinary turn they "
    "agree, and on a support-gate turn they legitimately differ — agreement "
    "is an observation about this turn, not an invariant"
)


@dataclass(frozen=True)
class CockpitTurnPaths:
    logs_dir: Path

    @classmethod
    def defaults(cls) -> "CockpitTurnPaths":
        from core.infra import paths

        return cls(logs_dir=paths.logs_dir())

    @property
    def traces_dir(self) -> Path:
        return self.logs_dir / "traces"

    @property
    def recognition(self) -> Path:
        return self.logs_dir / "pre_planner_recognition.jsonl"

    @property
    def delivery(self) -> Path:
        return self.logs_dir / "candidate_delivery.jsonl"


def _excerpt(text: Any) -> str:
    s = str(text or "")
    return s if len(s) <= _EXCERPT else s[:_EXCERPT] + "…"


def _terminal_summary(state: str) -> str:
    if state == "replied":
        return "reply generated"
    if state == "errored":
        return "reply errored"
    if state == "timed_out":
        return "reply timed out"
    if state == "denied":
        return "reply denied"
    if state.startswith("s4_intercept"):
        return f"reply held by the clinical boundary ({state})"
    if not state:
        return "reply state not recorded"
    return f"reply ended: {state}"


def _load_traces(paths: CockpitTurnPaths, *, max_bytes: int, newest_files: int) -> tuple[list[tuple[dict, str]], dict]:
    d = paths.traces_dir
    if not d.is_dir():
        return [], {"status": "absent", "path": str(d)}
    files = sorted(d.glob("*.jsonl"))[-newest_files:]
    out: list[tuple[dict, str]] = []
    statuses = []
    for f in files:
        rows, st = _read_jsonl(f, max_bytes=max_bytes)
        statuses.append(st["status"])
        # Paths here are logs-relative; CockpitTurnPaths has no memory dir.
        rel = "logs/" + str(f.relative_to(paths.logs_dir))
        out.extend((r, rel) for r in rows)
    return out, {
        "status": "ok" if statuses and all(s == "ok" for s in statuses) else ("partial" if statuses else "absent"),
        "path": str(d),
        "files": [p.name for p in files],
    }


def list_turns(
    paths: CockpitTurnPaths | None = None,
    *,
    limit: int = 20,
    tz: ZoneInfo | None = None,
    max_bytes: int = 3_000_000,
    newest_files: int = 3,
) -> dict:
    """Recent owner turns, newest first, excerpts only."""
    paths = paths or CockpitTurnPaths.defaults()
    if tz is None:
        from core.time.temporal_spine import owner_timezone

        tz = owner_timezone()
    rows, status = _load_traces(paths, max_bytes=max_bytes, newest_files=newest_files)
    turns = []
    for t, rel in rows:
        at = _parse_iso(t.get("created_at"))
        if at is None:
            continue
        formation = t.get("formation_receipt") if isinstance(t.get("formation_receipt"), dict) else {}
        tools = t.get("tool_calls") if isinstance(t.get("tool_calls"), list) else []
        audit = t.get("audit") if isinstance(t.get("audit"), dict) else {}
        turns.append({
            "trace_id": str(t.get("trace_id") or ""),
            "at": _iso(at),
            "at_local": _iso_local(at, tz),
            "surface": _surface_short(t.get("surface")),
            "terminal_state": str(t.get("terminal_state") or ""),
            "terminal_summary": _terminal_summary(str(t.get("terminal_state") or "")),
            "latency_ms": t.get("latency_ms"),
            "user_excerpt": _excerpt(t.get("user_text")),
            "reply_excerpt": _excerpt(t.get("final_text_excerpt")),
            "tools_count": len(tools),
            "audit_changed_output": bool(audit.get("changed_output")),
            "formation_outcome": formation.get("outcome"),
            "source": rel,
        })
    turns.sort(key=lambda x: x["at"], reverse=True)
    return {"kind": KIND_TURNS, "turns": turns[: max(1, int(limit))], "sources": {"traces": status}}


JOIN_BASIS = "percept_text_sha256 == sha256(trace.user_text), recognition within 15 min after the turn"
_JOIN_WINDOW_S = 15 * 60


def _percept_hash(user_text: Any) -> str:
    import hashlib

    return hashlib.sha256(str(user_text or "").encode("utf-8")).hexdigest()


def _recognition_for_trace(path: Path, *, percept_hash: str, trace_at: datetime | None, max_bytes: int) -> tuple[list[dict], dict]:
    """Recognition rows for this turn. Live shape: `percept_trace_id` is a
    Telegram update id, not a trace id; the mechanical join is the sha256 of
    the owner text, bounded to the minutes after the turn so an identical
    message on another day does not join."""
    rows, st = _read_jsonl(path, max_bytes=max_bytes)
    out = []
    for r in rows:
        if str(r.get("percept_text_sha256") or "") != percept_hash:
            continue
        at = _parse_iso(r.get("recorded_at"))
        if trace_at is not None and at is not None:
            delta = (at - trace_at).total_seconds()
            if delta < -60 or delta > _JOIN_WINDOW_S:
                continue
        out.append(r)
    return out, st


def _delivery_for_trace(path: Path, *, percept_hash: str, percept_ids: set[str], max_bytes: int) -> tuple[list[dict], dict]:
    """Delivery rows for this turn: same percept hash, and the same percept id
    as a recognition row that joined (delivery rows carry no time of their own)."""
    rows, st = _read_jsonl(path, max_bytes=max_bytes)
    out = [
        r for r in rows
        if str(r.get("percept_text_sha256") or "") == percept_hash
        and (not percept_ids or str(r.get("percept_trace_id") or "") in percept_ids)
    ]
    return out, st


def build_turn(
    paths: CockpitTurnPaths | None = None,
    *,
    trace_id: str,
    tz: ZoneInfo | None = None,
    max_bytes: int = 3_000_000,
    newest_files: int = 7,
) -> dict:
    """The inspector view for one trace. Read-only; never raises on a bad row."""
    paths = paths or CockpitTurnPaths.defaults()
    if tz is None:
        from core.time.temporal_spine import owner_timezone

        tz = owner_timezone()
    trace_id = str(trace_id or "")
    rows, trace_status = _load_traces(paths, max_bytes=max_bytes, newest_files=newest_files)
    hit = next(((t, rel) for t, rel in rows if str(t.get("trace_id") or "") == trace_id), None)
    sources = {"traces": trace_status}
    if hit is None:
        return {"kind": KIND_TURN, "found": False, "trace_id": trace_id, "sources": sources}
    t, rel = hit
    at = _parse_iso(t.get("created_at"))
    state = str(t.get("terminal_state") or "")

    percept_hash = _percept_hash(t.get("user_text"))
    recog_rows, sources["pre_planner_recognition"] = _recognition_for_trace(
        paths.recognition, percept_hash=percept_hash, trace_at=at, max_bytes=max_bytes)
    percept_ids = {str(r.get("percept_trace_id") or "") for r in recog_rows if r.get("percept_trace_id")}
    join_candidates = {"recognition_rows": len(recog_rows), "distinct_percepts": len(percept_ids)}
    if len(percept_ids) > 1:
        # Two different percepts (Telegram update ids) share this text within the
        # window. No nearest-match guessing: the join is ambiguous and nothing
        # from either is attributed to this turn.
        join_state, join_standing = "ambiguous", STANDING_UNKNOWN
        recog_rows, deliv_rows = [], []
        sources["candidate_delivery"] = _read_jsonl(paths.delivery, max_bytes=max_bytes)[1]
    else:
        deliv_rows, sources["candidate_delivery"] = _delivery_for_trace(
            paths.delivery, percept_hash=percept_hash, percept_ids=percept_ids, max_bytes=max_bytes)
        join_state = "joined" if recog_rows else "none"
        # A hash + time-window join is a derivation, never a witnessed identity.
        join_standing = STANDING_DERIVED if recog_rows else STANDING_UNKNOWN

    # ── material ─────────────────────────────────────────────────────────
    receipts = t.get("prompt_delivery_receipts") if isinstance(t.get("prompt_delivery_receipts"), list) else []
    prompt_delivery = []
    for r in receipts:
        if not isinstance(r, dict):
            continue
        items = r.get("items") if isinstance(r.get("items"), list) else []
        reasons = Counter(
            str(i.get("undelivered_reason"))
            for i in items
            if isinstance(i, dict) and i.get("undelivered_reason")
        )
        prompt_delivery.append({
            "receipt_id": r.get("receipt_id"),
            "renderer": r.get("renderer"),
            "disposition": r.get("disposition"),
            "selected_count": r.get("selected_count"),
            "delivered_count": r.get("delivered_count"),
            "undelivered_count": r.get("undelivered_count"),
            "complete": r.get("complete"),
            "undelivered_reasons": dict(reasons),
            "source_types": dict(Counter(str(i.get("source_type")) for i in items if isinstance(i, dict))),
            "prompt_sha256": r.get("prompt_sha256"),
        })
    anc = t.get("evidence_ancestry") if isinstance(t.get("evidence_ancestry"), dict) else {}
    exposures = anc.get("exposures") if isinstance(anc.get("exposures"), list) else []
    recovery = t.get("recovery_aperture_receipt") if isinstance(t.get("recovery_aperture_receipt"), dict) else {}
    memory_ids = t.get("memory_ids") if isinstance(t.get("memory_ids"), list) else []
    lived_ids = t.get("lived_recall_ids") if isinstance(t.get("lived_recall_ids"), list) else []
    material = {
        "standing": STANDING_WITNESSED,
        "join_basis": JOIN_BASIS,
        "join_state": join_state,
        "join_standing": join_standing,
        "join_candidates": join_candidates,
        "percept_text_sha256": percept_hash,
        "memory_ids_count": len(memory_ids),
        "lived_recall_ids_count": len(lived_ids),
        "prompt_delivery": prompt_delivery,
        "evidence_ancestry": {
            "outcome_class": anc.get("outcome_class"),
            "reply_path": anc.get("reply_path"),
            "citation_coverage": anc.get("citation_coverage"),
            "reply_grounding": anc.get("reply_grounding"),
            "exposures_count": len(exposures),
            "delivered_count": sum(1 for e in exposures if isinstance(e, dict) and e.get("delivered")),
        } if anc else {"status": "not_recorded"},
        "recovery_aperture": {
            "aperture_searched": recovery.get("aperture_searched"),
            "candidate_count": recovery.get("candidate_count"),
            "coverage_known": recovery.get("coverage_known"),
        } if recovery else {"status": "not_recorded"},
        "recognition": [
            {
                "standing": STANDING_DERIVED,
                "recorded_at": r.get("recorded_at"),
                "candidate_count": r.get("candidate_count"),
                "coverage": r.get("coverage"),
                "nominations_count": len(r.get("nominations") or []) if isinstance(r.get("nominations"), list) else 0,
                "selection_refused": r.get("selection_refused"),
                "recognizer": r.get("recognizer"),
            }
            for r in recog_rows
        ],
        "delivery": [
            {
                "standing": STANDING_DERIVED,
                "stage": r.get("stage"),
                "outcome": r.get("outcome"),
                "revision_standing": r.get("revision_standing"),
                "still_current": r.get("still_current"),
                "nominated_artifact_id": r.get("nominated_artifact_id"),
                "may_be_causal_root": r.get("may_be_causal_root"),
                "is_independently_grounded_evidence": r.get("is_independently_grounded_evidence"),
            }
            for r in deliv_rows
        ],
    }

    # ── body ─────────────────────────────────────────────────────────────
    def _block(value, *, absent_note: str):
        if isinstance(value, dict) and value:
            return {"standing": STANDING_WITNESSED, "fields": _strip(value)}
        return {"standing": STANDING_UNKNOWN, "note": absent_note}

    body = {
        "runtime_continuity": _block(t.get("runtime_continuity"), absent_note="no runtime-continuity block on this trace"),
        "temporal_proprioception": _block(t.get("temporal_proprioception"), absent_note="no temporal-proprioception block on this trace"),
        "body_packet": {
            "standing": STANDING_UNKNOWN,
            "note": "traces carry no body-evidence receipt field; a body packet is appended only when a tool ran (see tools)",
        },
        "signal_receipts": {
            "standing": STANDING_UNKNOWN,
            "note": "no per-turn signal receipt store exists; Ambient values are live polls, not turn evidence",
        },
    }

    # ── tools ────────────────────────────────────────────────────────────
    raw_tools = t.get("tool_calls") if isinstance(t.get("tool_calls"), list) else []
    calls = []
    for c in raw_tools:
        if not isinstance(c, dict):
            continue
        calls.append({
            "name": c.get("name"),
            "args_excerpt": _excerpt(c.get("args_summary"))[:120],
            "status": c.get("status"),
            "elapsed_ms": c.get("elapsed_ms"),
            "output_chars": len(str(c.get("output_summary") or "")),
            "error_excerpt": _excerpt(c.get("error_summary"))[:120],
            "exec_state": c.get("exec_state") if isinstance(c.get("exec_state"), dict) else None,
        })
    tools = {
        "standing": STANDING_WITNESSED,
        "count": len(calls),
        "calls": calls,
        "note": "empty list recorded: a synthesis-only turn" if not calls else "typed exec_state from the producing organ where reported",
    }

    # ── written ──────────────────────────────────────────────────────────
    audit = t.get("audit") if isinstance(t.get("audit"), dict) else {}
    formation = t.get("formation_receipt") if isinstance(t.get("formation_receipt"), dict) else {}
    intervention = t.get("support_gate_intervention") if isinstance(t.get("support_gate_intervention"), dict) else {}
    hashes = {
        "final_text_hash": t.get("final_text_hash"),
        "sent_text_hash": t.get("sent_text_hash"),
        "history_stored_text_hash": t.get("history_stored_text_hash"),
    }
    named = [v for v in hashes.values() if v]
    hashes_agree = bool(named) and len(set(named)) == 1
    written = {
        "standing": STANDING_WITNESSED,
        "hashes": hashes,
        "hashes_agree": hashes_agree,
        "hashes_note": HASHES_NOTE,
        "stored_text_hash": t.get("stored_text_hash"),
        "stored_text_hash_status": "deprecated",
        "support_gate_intervention": intervention,
        "delivered_text_origin": t.get("delivered_text_origin"),
        "audit_ran": audit.get("ran"),
        "audit_changed_output": bool(audit.get("changed_output")),
        "audit_flags_count": len(audit.get("flags") or []) if isinstance(audit.get("flags"), list) else None,
        "formation_outcome": formation.get("outcome"),
        "formation_detail": formation.get("detail"),
    }

    # ── ledger ───────────────────────────────────────────────────────────
    recorded = [
        f"audit.changed_output = {str(bool(audit.get('changed_output'))).lower()} (literal pre/post comparison)",
        f"delivered_text_origin = {t.get('delivered_text_origin') or 'not recorded'}",
        f"terminal_state = {state or 'not recorded'}",
        ("final, sent and history hashes agree on this turn" if hashes_agree
         else "final, sent and history hashes differ on this turn"
              + (f" (support gate: {intervention.get('reason')})" if intervention.get("reason") else "")),
        f"{len(memory_ids)} memory ids in scope; {sum(int(p.get('delivered_count') or 0) for p in prompt_delivery)} delivered by receipt",
    ]
    unknown = [
        "whether any delivered memory was relevant, believed or used",
        "still_current of any historical candidate (permanently unknown by design)",
        "referent of any delivered candidate unless a structural edge already proves it",
        "body signals beyond the recorded runtime-continuity and temporal blocks",
    ]
    for d in material["delivery"]:
        if d.get("revision_standing") == "unknown":
            unknown.append(f"revision standing of candidate {str(d.get('nominated_artifact_id') or '?')[:12]} (recorded as unknown)")
    if join_state == "ambiguous":
        unknown.append(
            f"which recognition/delivery rows belong to this turn: ambiguous "
            f"({join_candidates['distinct_percepts']} percepts share this text in the window; none attributed)"
        )
    elif join_state == "joined":
        unknown.append("recognition/delivery attribution is derived (text hash + time window), not a recorded identity")

    raw = _strip(t)
    for keep in ("user_text", "final_text_excerpt"):
        if keep in t:
            raw[keep] = _excerpt(t.get(keep)) if keep == "user_text" else t.get(keep)

    return {
        "kind": KIND_TURN,
        "found": True,
        "trace_id": trace_id,
        "at": _iso(at) if at else None,
        "at_local": _iso_local(at, tz) if at else None,
        "surface": _surface_short(t.get("surface")),
        "terminal_state": state,
        "terminal_summary": _terminal_summary(state),
        "latency_ms": t.get("latency_ms"),
        "user_excerpt": _excerpt(t.get("user_text")),
        "reply_excerpt": _excerpt(t.get("final_text_excerpt")),
        "material": material,
        "body": body,
        "tools": tools,
        "written": written,
        "ledger": {"recorded": recorded, "unknown": unknown},
        "raw": raw,
        "source": rel,
        "sources": sources,
    }
