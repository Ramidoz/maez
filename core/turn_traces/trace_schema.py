# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Trace schema — Slice 1 of the trace-harness work.

One :class:`Trace` per owner-bridge /message turn. Field names lean
OpenTelemetry-friendly (``trace_id``, ``attributes``-style nested
dicts) so a future export adapter can map to OTel GenAI spans without
reshaping in-memory data. v1 is local-only JSONL; nothing here depends
on a tracing SDK.

Honesty contract for the schema itself:

- ``audit.changed_output`` is a literal pre/post comparison hash, not a
  guess. The daemon stamps it from the actual two strings.
- ``sent_text_hash`` / ``final_text_hash`` / ``history_stored_text_hash``
  each hash a NAMED artifact. **Equality is not the invariant.** The
  invariant is that each named hash describes the bytes its name claims
  to describe. On an ordinary turn all three agree; on a
  support-gate-transformed turn the owner saw a co-authored composite
  while history kept Maez's own pre-gate words, so they legitimately
  differ and `support_gate_intervention` says why.
  ``stored_text_hash`` predates this distinction, was stamped from the
  delivered text, and is ambiguous across a turn's multiple storage
  destinations. It is retained and deprecated, never redefined, so
  historical traces keep meaning what they meant.
- ``tool_calls`` is an empty list when no tools ran, NOT ``None``. The
  empty list is the truthful representation of "synthesis-only turn".
- ``terminal_state`` is set explicitly: ``"replied"``, ``"errored"``,
  ``"timed_out"``, etc. There is no implicit "success".
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any


def new_trace_id() -> str:
    """Return a fresh 24-hex-char trace id. Local-only collision space
    (one machine, one process); 24 hex is overkill but cheap."""
    return secrets.token_hex(12)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_text(text: str) -> str:
    """SHA-256 hex of the text, first 16 chars. Short enough to read in
    a JSONL line, long enough to confirm equality of three reply
    strings without storing the whole text three times."""
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class ToolCall:
    """One tool invocation within a turn. Surfaces that run a tool loop
    populate this; the owner-bridge /message endpoint typically yields
    empty `tool_calls` because synthesis is text-only."""

    name: str
    args_summary: str = ""
    status: str = ""  # "ok", "error", "timeout", "denied"
    elapsed_ms: int = 0
    output_summary: str = ""
    error_summary: str = ""
    # 2026-08-30. The producing organ's typed authority/execution state
    # (`authority_decision`, `execution_started`, `execution_completed`,
    # `result_status`, `failure_phase`, `failure_reason`). Optional: a
    # producer that does not report it leaves this None, and legacy
    # rows read back unchanged.
    exec_state: dict[str, Any] | None = None
    # 2026-08-31 planner/synthesis perceptual parity. One action result
    # must yield ONE bounded percept shared by the planner that chooses
    # the next action and the voice that reports it. These fields make
    # the equivalence provable from the trace instead of assumed:
    # planner_percept_hash == synthesis_percept_hash for a current-turn
    # observation, and any future divergence is a visible, counted
    # boundary rather than a silent second slice.
    raw_output_chars: int = 0
    planner_percept_chars: int = 0
    planner_percept_hash: str = ""
    synthesis_percept_chars: int = 0
    synthesis_percept_hash: str = ""
    # 2026-09-02 cognitive ancestry. `call_id` is the execution
    # fingerprint (action + execution-relevant params) — the stable
    # identity a pass's `descendants` names. `produced_by_pass_id` is
    # the inference pass whose OUTPUT was parsed into this call:
    # artifact flow, not timing. Both "" on pre-ancestry rows.
    call_id: str = ""
    produced_by_pass_id: str = ""
    # Identity Spine V0: dedup identity, kept apart from the execution root.
    execution_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ToolCall":
        """Build from a producer dict, ignoring keys this schema does not
        model.

        This exists because of a real incident: on 2026-08-30 a new
        `exec_state` key was added to the producer dict, `ToolCall(**tc)`
        raised `TypeError`, and the surrounding try/except discarded the
        ENTIRE turn trace — every owner turn carrying a typed tool call
        vanished from `logs/traces/` while looking healthy from outside.

        A trace must never be lost because one field it did not expect
        appeared. Unknown keys are dropped, not fatal.
        """
        if not isinstance(data, dict):
            raise TypeError(f"ToolCall.from_dict expects a dict, got {type(data)!r}")
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class AuditInfo:
    """Did audit run on this turn, and did it modify the reply?

    `ran` is True iff `core.safety.audited_output.audit_assistant_text`
    was invoked successfully (no exception). `changed_output` is True
    iff the pre-audit and post-audit text hashes differ — a literal
    comparison, not a guess.
    """

    ran: bool = False
    changed_output: bool = False
    flags: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Trace:
    """One /message turn, structured.

    Required fields are populated by ``handle_message`` at well-defined
    points: ``trace_id`` + ``created_at`` at entry, ``memory_ids`` after
    Chroma recall, ``lived_recall_ids`` after the lived brief is built,
    ``tool_calls`` from the surface adapter (default empty),
    ``audit`` from the audit pre/post comparison, ``*_text_hash`` from
    the three reply strings, ``latency_ms`` at exit, ``terminal_state``
    on every code path that returns or raises.
    """

    trace_id: str
    created_at: str
    surface: str
    user_text: str = ""
    memory_ids: list[str] = field(default_factory=list)
    lived_recall_ids: list[str] = field(default_factory=list)
    # 2026-08-31 outcome<->evidence ancestry seam (consolidation phase 2A).
    # `memory_ids` and `lived_recall_ids` above are what retrieval SELECTED;
    # the recall block is trimmed afterwards, so some of them never reached
    # cognition. This field records, per item, which surface carried it and
    # whether it was actually DELIVERED, joined to the outcome that followed.
    #
    # Ancestry only. It answers "which lived evidence was available before
    # this outcome", and deliberately assigns no credit: a grounded turn
    # does not make its evidence good, an ungrounded turn does not make its
    # evidence bad. See core/learning/evidence_ancestry.py.
    evidence_ancestry: dict[str, Any] = field(default_factory=dict)
    # 2026-08-31. A typed record when a text-only stage emitted an
    # executable control envelope: stage, raw-output hash and length,
    # and executed=false. Present only on violation, so its absence is
    # not evidence of anything.
    role_violation: dict[str, Any] = field(default_factory=dict)
    # Phase 2B-B formation receipt. Present on every eligible turn,
    # including the ordinary case where nothing was nominated — silence
    # must not masquerade as absence of formation.
    formation_receipt: dict[str, Any] = field(default_factory=dict)
    # Prompt delivery receipts — the CANONICAL record of which selected
    # working-set items crossed the seam into the model's context. A
    # sequence because one turn may hold two rendering attempts: a lean
    # attempt that declined for incomplete delivery, then the focused
    # fallback that was used. Full item ids and full content hashes live
    # here; the daemon log carries only a bounded summary, so this is the
    # artifact a later reader reconstructs coverage from. Empty when no
    # focused/lean rendering ran — absence is not evidence of delivery.
    prompt_delivery_receipts: list[dict[str, Any]] = field(default_factory=list)
    # Phase 2B-C0 recovery aperture. Which interpretation-candidate
    # identities were inside a provably complete search boundary on this
    # turn — with no selector run and nothing delivered. Identities and
    # digests only; candidate text is structurally absent. Empty when the
    # pass did not run, which is not evidence the aperture was empty.
    recovery_aperture_receipt: dict[str, Any] = field(default_factory=dict)
    # 2026-09-01. Present only when the support gate wrote substrate-
    # authored spans into a reply Maez had already finished. Carries the
    # raw and final hashes and the exact spans, so the delivered artifact
    # can be decomposed into model-authored and substrate-authored
    # segments. Absent on ordinary turns, so its absence is not a claim.
    support_gate_intervention: dict[str, Any] = field(default_factory=dict)
    # 2026-09-02 cognitive ancestry. Every gateway-governed inference pass
    # recorded inside this owner turn's episode, in order, as full pass
    # records (immutable ids, both input frames, both output frames,
    # served model, sampling, timing, proven parent edges). The canonical
    # sink is logs/inference_passes.jsonl; this copy exists so a turn's
    # lineage is joinable from its own trace. Empty when ancestry is off
    # — absence is not evidence that no inference ran.
    inference_passes: list[dict[str, Any]] = field(default_factory=list)
    # 2026-09-02. A turn the S4 clinical boundary answered instead of
    # cognition. Present ONLY on intercepted turns; its presence together
    # with an empty ``inference_passes`` is the honest statement that the
    # substrate spoke and Maez did not. Before this existed the branch
    # returned before ``handle_message`` and the turn — including the
    # owner's own utterance — was written nowhere at all.
    s4_intercept: dict[str, Any] = field(default_factory=dict)
    # 2026-09-02. Evidence labels are a CLOSED namespace: valid only if the
    # substrate issued them for this pass. Records what was issued, which
    # of those the model used, and which evidence-shaped labels it invented.
    # Stripping a fabricated label from the delivered text must not erase
    # the evidence that it was fabricated.
    evidence_label_audit: dict[str, Any] = field(default_factory=dict)
    # 2026-09-02. The owner-gap continuity summary this turn's cognition
    # received: how many runtime boundaries fell in the interval since the
    # previous owner message, and with what coverage. Present so the claim
    # "the body told it the truth about its own absence" is falsifiable
    # from the record instead of asserted.
    runtime_continuity: dict[str, Any] = field(default_factory=dict)
    # 2026-09-02. The ONE temporal packet this turn built: its sha256 plus
    # the clock fact and runtime-continuity summary that produced it. The
    # same hash must appear as a frame-addressed `temporal_proprioception`
    # component on both the planner and the synthesis pass — otherwise the
    # acting and speaking stages did not share a present.
    temporal_proprioception: dict[str, Any] = field(default_factory=dict)
    # Working-self goal hierarchy assembled at this turn. Each entry is
    # a compact ``"source: text"`` label (e.g.
    # ``"cares_about: Rohit cares about truthful continuity"``). Empty
    # by default; populated when ``MAEZ_WORKING_SELF`` is enabled and
    # ``assemble_goals`` returns a non-empty hierarchy. Conway 2000 +
    # Park 2023 — observability for goal-driven retrieval (Session 3).
    working_self_goals: list[str] = field(default_factory=list)
    # Wondering-pursuit decision for this turn (Slice 2 of post-audit
    # work). ``pursuit_decision`` is one of ``"surface"`` /
    # ``"hold"`` / ``"errored"`` / ``""`` (not run). When pursuit
    # was evaluated, the remaining fields carry the score, the
    # wondering question (truncated), and the per-axis component
    # scores (goal / recency / register / quality) so the trace
    # answers "did Maez decide to surface a wondering this turn,
    # and why?". Lai et al. 2024 framework + Conway 2000.
    # ``"errored"`` distinguishes evaluator-raised from legitimate-
    # hold (audit M2 fix from Session 2) so observability never
    # misreports a failure path as a hold.
    pursuit_decision: str = ""
    pursuit_score: float = 0.0
    pursuit_question: str = ""
    pursuit_components: dict[str, float] = field(default_factory=dict)
    tool_calls: list[ToolCall] = field(default_factory=list)
    audit: AuditInfo = field(default_factory=AuditInfo)
    final_text_excerpt: str = ""
    final_text_hash: str = ""
    sent_text_hash: str = ""
    # AMBIGUOUS — retained, deprecated, never redefined. Historically the
    # daemon stamped this from the delivered text, and a turn can write
    # more than one storage record (the web-grounded split), so "the
    # stored bytes" was never a single artifact. Do NOT read it as the
    # autobiographical payload; read `history_stored_text_hash`.
    stored_text_hash: str = ""
    # 2026-09-01. sha256 of the bytes actually written as the
    # assistant-history / autobiographical artifact, hashed where that
    # payload is chosen rather than inferred from the delivered text.
    # On a support-gate-transformed turn this LEGITIMATELY differs from
    # `sent_text_hash`: the owner saw a co-authored composite while
    # history kept Maez's own pre-gate words.
    history_stored_text_hash: str = ""
    # 2026-08-31. The excerpt used to be a bare `reply[:500]` slice of
    # replies running 2,500-5,600 characters, with nothing saying a slice
    # had been taken. Grading what Maez concluded required screenshots on
    # three consecutive turns, and the same invisible boundary let a
    # reviewer mistake an excerpt for the whole cognitive output. The
    # research instrument must obey the doctrine it is used to verify:
    # a bounded view states its own bounds, quantitatively.
    final_text_total_chars: int = 0
    final_text_excerpt_chars: int = 0
    final_text_truncated: bool = False
    final_text_omitted_chars: int = 0
    delivered_text_origin: str = ""
    latency_ms: int = 0
    terminal_state: str = ""
    error: str = ""
    # Identity Spine V0. `turn_root_id` is the full identity every record
    # written during this turn shares (egress rows, routing observations);
    # when a turn root is bound it IS the trace_id. `execution_root_ids`
    # lists the roots of the tool calls this turn executed or attempted.
    turn_root_id: str = ""
    execution_root_ids: list[str] = field(default_factory=list)

    # A generous safety bound. Replies run a few thousand characters and
    # trace rows already average ~8 KB, so retaining the delivered reply
    # is operationally cheap and far more truthful than another small
    # slice. The cap exists only for pathological output, and when it
    # bites the view says so with counts rather than ending mid-word.
    FINAL_TEXT_CAP: int = 20000

    def set_final_text(self, text: str, *, origin: str = "") -> None:
        """Record the owner-facing reply and the shape of what was kept.

        Single writer, so every trace row describes its own aperture the
        same way and a reader can never mistake an excerpt for the whole.
        """
        from core.infra.bounded_text import bounded

        text = text or ""
        total = len(text)
        kept = bounded(text, self.FINAL_TEXT_CAP)
        self.final_text_excerpt = kept
        self.final_text_total_chars = total
        self.final_text_excerpt_chars = len(kept)
        self.final_text_truncated = total > self.FINAL_TEXT_CAP
        self.final_text_omitted_chars = max(0, total - len(kept))
        if origin:
            self.delivered_text_origin = str(origin)

    @classmethod
    def start(cls, *, surface: str, user_text: str = "") -> "Trace":
        from core.actions.execution_identity import current_turn_root

        bound = current_turn_root()
        return cls(
            trace_id=bound or new_trace_id(),
            turn_root_id=bound,
            created_at=_now_iso(),
            surface=surface,
            # Cap user_text in the trace so a multi-MB paste doesn't
            # bloat every JSONL line; full text lives in memory storage.
            user_text=(user_text or "")[:2000],
        )

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        # Synthesis uses the original in-process percept. Keep only coverage,
        # provenance and percept hashes on the durable trace.
        for call in row["tool_calls"]:
            if isinstance(call, dict) and call.get("name") == "consult_frontier":
                call["output_summary"] = ""
        return row

    def to_jsonl_line(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))


# Lightweight ID extractor for the lived recall brief. The brief is
# rendered by `core.memory.lived_recall.build_lived_recall_brief` and
# carries evidence ids in the form ``[ep:ep-XXX | sources: core-YYY]``.
# The trace captures these so a future harness can verify the model's
# reply cited evidence the brief actually surfaced.
_EVIDENCE_ID_RE = re.compile(
    r"\b("
    r"ep-[a-f0-9]+"          # episode id
    r"|core-[a-f0-9]+"       # core memory id
    r"|followup-doc:[^\]\s]+"  # followup doc id (carries a path)
    r")\b"
)


def extract_evidence_ids(brief_text: str) -> list[str]:
    """Pull every `ep-…`, `core-…`, `followup-doc:…` id out of a lived
    recall brief, deduplicating while preserving first-seen order. An
    empty or None brief yields an empty list — never raises."""
    if not brief_text:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _EVIDENCE_ID_RE.finditer(brief_text):
        eid = match.group(1)
        if eid not in seen:
            seen.add(eid)
            ordered.append(eid)
    return ordered
