# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Cognitive ancestry, Phase 1 — the causal skeleton of Maez's own inference.

    This is provenance anatomy, not introspection.

Every inference that traverses `brain_gateway` becomes an immutable pass
record: what it was handed, what the server actually received, what came
back, under which brain and runtime instance, inside which episode, and —
only when provable — which earlier pass's artifact it consumed.

WHAT A PARENT EDGE IS, AND IS NOT

    P2 happened after P1                      -> NOT a parent edge
    P2's input contains a component whose     -> parent edge, with the
    sha256 equals P1's output sha256             equality named as evidence

Temporal order is never parentage. An edge exists only by exact artifact
identity: a declared input component of P2 hashing equal to an output
artifact of an earlier pass in the same episode, or a producer explicitly
declaring the artifact it consumed. No substring search, no adjacency, no
inference. Passes with no proven flow share an episode and carry no edge.
An empty DAG is an honest DAG.

TWO INPUT FRAMES, TWO OUTPUT FRAMES

    gateway_input_sha256        what cognition assembled (messages)
    sanitized_input_sha256      after the backend sanitizer, if any
    wire_input_sha256           the exact request body the server got
    input_transformation        names every step between the first and last

    raw_output_sha256           what the server emitted
    postprocessed_output_sha256 what the caller received
    output_transformation       "" when identical, else the step's name

The wire artifact is the load-bearing answer to "what did this brain see?"

COVERAGE SCOPE

`coverage_scope = "gateway_governed"`. The claim is NOT "every inference
Maez performs". Known bypasses are enumerated in `KNOWN_BYPASSES` and are
outside the claim until proven routed through the gateway.

HARD PROHIBITIONS (Phase 1)

No hidden activations, KV caches or logits. No embeddings or learned
navigation. No change to prompts, model-visible bytes, scheduling or
preemption. No memory created from pass records. Maez does not retrieve or
passively see this lineage. No semantic "reason why" labels.
"""
from __future__ import annotations

import contextvars
import hashlib
import contextlib
import json
import logging
import uuid
from dataclasses import dataclass, asdict, replace
from pathlib import Path

logger = logging.getLogger(__name__)

FLAG = "MAEZ_COGNITIVE_ANCESTRY_ENABLED"
_LOG_NAME = "inference_passes.jsonl"

# G5 M10, 2026-09-05. Two states, and the second is not a soft version of the
# first. `wire_frame` means components were addressed against the bytes actually
# transmitted. `unknown` means the authoritative frame was unavailable and
# NOTHING was attested — never that verification passed against a substitute.
DECLARED_COVERAGE_WIRE_FRAME = "wire_frame"
DECLARED_COVERAGE_UNKNOWN = "unknown"
DECLARED_COVERAGE_STATES = (DECLARED_COVERAGE_WIRE_FRAME, DECLARED_COVERAGE_UNKNOWN)


SCHEMA_VERSION = "inference_pass.v1"
COVERAGE_GATEWAY_GOVERNED = "gateway_governed"

EPISODE_OWNER_TURN = "owner_turn"
EPISODE_AUTONOMOUS_CYCLE = "autonomous_cycle"
EPISODE_PROACTIVE = "autonomous_proactive"
EPISODE_UNKNOWN = "unknown"

# Model-call paths that do NOT traverse brain_gateway. Recorded so the
# coverage claim can never quietly widen to include them (falsifier 10).
KNOWN_BYPASSES = (
    "core.routing.llm_client.chat_direct -> _chat_primary_openai (routing_comprehension)",
    "core.routing.llm_client.chat(stream=True) -> backend stream (no current callers)",
    "core.cognition.grounding_judge -> urllib to JUDGE_BASE_URL /v1/chat/completions",
    "core.cognition.support_verifier.HttpSupportVerifier -> http://127.0.0.1:8083",
    "core.routing.fast_backend_local -> requests.post(OLLAMA_URL)",
    "core.cognition.correction_hearing -> gateway-governed, deliberately unrecorded (owner-private)",
)


def enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FLAG)


def sha256_hex(data) -> str:
    if isinstance(data, bytes):
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha256((data or "").encode("utf-8")).hexdigest()


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str)


# ------------------------------------------------------------------ #
#  Episode identity — carried by contextvars, which propagate across   #
#  the executor hops this codebase already uses                        #
#  (`brain_gateway.copy_current_context_callable`).                    #
# ------------------------------------------------------------------ #

@dataclass(frozen=True)
class Episode:
    episode_id: str
    episode_kind: str
    # Producer-declared artifacts a later pass may prove it consumed
    # (e.g. a tool observation's hash). Append-only within the episode.
    declared_artifacts: tuple = ()


_EPISODE: contextvars.ContextVar[Episode | None] = contextvars.ContextVar(
    "maez_cognitive_episode", default=None)
# Passes recorded in the current episode, in order. Parent edges are
# resolved against these, never against anything outside the episode.
_EPISODE_PASSES: contextvars.ContextVar[list | None] = contextvars.ContextVar(
    "maez_cognitive_episode_passes", default=None)


def open_episode(*, episode_id: str, episode_kind: str):
    """Enter an episode. Returns a token; pass it to `close_episode`."""
    ep = Episode(episode_id=str(episode_id or ""), episode_kind=str(episode_kind or EPISODE_UNKNOWN))
    t1 = _EPISODE.set(ep)
    t2 = _EPISODE_PASSES.set([])
    return (t1, t2)


def close_episode(token) -> None:
    try:
        t1, t2 = token
        _EPISODE.reset(t1)
        _EPISODE_PASSES.reset(t2)
    except Exception:  # pragma: no cover
        pass


def current_episode() -> Episode | None:
    return _EPISODE.get()


def declared_wire_witness(pass_id: str, label: str, digest: str) -> bool:
    """Closed in-process lookup only; never reads logs or returns context/output.

    Absence (including the default-OFF flag) is UNKNOWN to the caller.
    """
    if not pass_id:
        return False
    for rec in _EPISODE_PASSES.get() or ():
        if rec.pass_id == pass_id and rec.declared_coverage == DECLARED_COVERAGE_WIRE_FRAME:
            return any(c.label == label and c.sha256 == digest and c.verified
                       and c.occurrences == 1 for c in rec.declared_components)
    return False


def drain_episode_passes() -> list:
    """Return (and clear) the passes recorded in the current episode."""
    lst = _EPISODE_PASSES.get()
    if lst is None:
        return []
    out = list(lst)
    lst.clear()
    return out


# ------------------------------------------------------------------ #
#  The pass record                                                     #
# ------------------------------------------------------------------ #

@dataclass(frozen=True)
class InputComponent:
    label: str
    sha256: str
    chars: int


@dataclass(frozen=True)
class ParentEdge:
    parent_pass_id: str
    # The equality that proves the edge. Never "it came before".
    evidence: str


@dataclass(frozen=True)
class InferencePass:
    schema_version: str
    pass_id: str
    runtime_instance_id: str
    episode_id: str
    episode_kind: str
    purpose: str
    priority: int
    backend: str
    coverage_scope: str

    model_requested: str
    # As the serving runtime reported it. "" when the backend did not
    # say — never filled from config.
    model_served: str

    gateway_input_sha256: str
    sanitized_input_sha256: str
    wire_input_sha256: str
    input_transformation: str
    input_components: tuple

    body_packet_sha256: str
    sampling: dict

    started_at_wall: str
    ended_at_wall: str
    started_at_mono: float
    ended_at_mono: float
    server_prompt_ms: int | None

    raw_output_sha256: str
    postprocessed_output_sha256: str
    output_transformation: str
    output_chars: int

    # 2026-09-02. WHAT computation ran, as declared by the stage that ran it.
    # `purpose` is a gateway SCHEDULING label and five distinct stages share
    # `owner_reply` (brain_loop's planner and its consent variant, the
    # card-reply classifier, and two self-claim audit calls). This says which
    # one. Empty means the producer declared nothing — unattributed and
    # visible, never inferred from sampling or prompt length.
    producer_id: str = ""
    declared_components: tuple = ()
    # G5 M10: whether components could be addressed against the frame actually
    # transmitted. `unknown` means the authoritative frame was unavailable.
    declared_coverage: str = DECLARED_COVERAGE_UNKNOWN
    parent_pass_ids: tuple = ()
    parent_evidence: tuple = ()
    # Tool/action descendants by stable id; filled by the producer that
    # PARSES this pass's output into actions (artifact flow), never by
    # timing.
    descendants: tuple = ()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["input_components"] = [asdict(c) if not isinstance(c, dict) else c
                                 for c in self.input_components]
        d["declared_components"] = [asdict(c) if not isinstance(c, dict) else c
                                    for c in self.declared_components]
        d["parent_evidence"] = [asdict(e) if not isinstance(e, dict) else e
                                for e in self.parent_evidence]
        d["parent_pass_ids"] = list(self.parent_pass_ids)
        d["descendants"] = list(self.descendants)
        return d


@dataclass(frozen=True)
class DeclaredComponent:
    """A named artifact a producer says it embedded — proven by ADDRESS.

    THE SCAR THIS AVOIDS (support-gate Attempt 1, 2026-09-01)

        Span offsets were recorded against the MARKED frame while the
        spans were read against the DELIVERED text. Both frames contained
        the substring, so "present" looked like proof and the coordinates
        pointed at the wrong bytes.

    So substring presence is not accepted as evidence here. The claim is
    made only when the packet occurs EXACTLY ONCE in exactly one message
    and the recovered slice equals the packet byte for byte:

        message[start:end] == packet

    Zero occurrences -> the stage did not receive it.
    More than one    -> ambiguous; the component is REFUSED, not guessed.

    A refusal is recorded rather than omitted, so "declared but
    unverifiable" stays distinguishable from "never declared".
    """

    label: str
    sha256: str
    chars: int
    verified: bool
    reason: str = ""
    message_index: int = -1
    message_role: str = ""
    message_sha256: str = ""
    start: int = -1
    end: int = -1
    occurrences: int = 0


_DECLARED_ARTIFACTS: contextvars.ContextVar[dict] = contextvars.ContextVar(
    "maez_declared_artifacts", default={}
)


@contextlib.contextmanager
def with_declared_artifacts(artifacts: dict):
    """Scope named artifacts whose presence on the wire must be proven."""
    token = _DECLARED_ARTIFACTS.set(dict(artifacts or {}))
    try:
        yield
    finally:
        _DECLARED_ARTIFACTS.reset(token)


def _verify_declared(messages) -> tuple:
    """Frame-address every declared artifact against the real messages."""
    declared = _DECLARED_ARTIFACTS.get() or {}
    if not declared:
        return ()
    out = []
    for label, text in declared.items():
        payload = str(text or "")
        if not payload:
            continue
        hits = []
        for i, m in enumerate(messages or []):
            if not isinstance(m, dict):
                continue
            content = str(m.get("content") or "")
            start = content.find(payload)
            while start != -1:
                hits.append((i, m.get("role", "?"), content, start))
                start = content.find(payload, start + 1)
        common = dict(
            label=str(label),
            sha256=sha256_hex(payload),
            chars=len(payload),
            occurrences=len(hits),
        )
        if len(hits) != 1:
            out.append(DeclaredComponent(
                **common, verified=False,
                reason="absent" if not hits else "ambiguous_multiple_occurrences",
            ))
            continue
        idx, role, content, start = hits[0]
        end = start + len(payload)
        if content[start:end] != payload:  # pragma: no cover - belt and braces
            out.append(DeclaredComponent(
                **common, verified=False, reason="slice_mismatch"))
            continue
        out.append(DeclaredComponent(
            **common, verified=True, message_index=idx, message_role=str(role),
            message_sha256=sha256_hex(content), start=start, end=end,
        ))
    return tuple(out)


def _components_from_messages(messages) -> tuple:
    out = []
    for i, m in enumerate(messages or []):
        if not isinstance(m, dict):
            continue
        content = str(m.get("content") or "")
        out.append(InputComponent(
            label=f"msg{i}:{m.get('role', '?')}",
            sha256=sha256_hex(content),
            chars=len(content),
        ))
    return tuple(out)


def _resolve_parents(components, prior_passes: list) -> tuple:
    """Parent edges by EXACT artifact identity only."""
    if not prior_passes:
        return ()
    by_output = {}
    for p in prior_passes:
        for key in ("raw_output_sha256", "postprocessed_output_sha256"):
            h = getattr(p, key, "") or ""
            if h:
                by_output.setdefault(h, (p.pass_id, key))
    edges = []
    seen = set()
    for c in components:
        hit = by_output.get(c.sha256)
        if hit and hit[0] not in seen:
            seen.add(hit[0])
            edges.append(ParentEdge(
                parent_pass_id=hit[0],
                evidence=f"input:{c.label}.sha256 == {hit[0]}.{hit[1]}",
            ))
    return tuple(edges)


def _log_path() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir()) / _LOG_NAME


def _append(row: dict) -> None:
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def record_pass(
    *,
    purpose: str,
    producer_id: str = "",
    priority: int,
    backend: str,
    model_requested: str,
    model_served: str,
    messages,
    sanitized_messages,
    wire_input_sha256: str,
    input_transformation: str,
    body_packet_sha256: str,
    sampling: dict,
    started_at_wall: str,
    ended_at_wall: str,
    started_at_mono: float,
    ended_at_mono: float,
    server_prompt_ms,
    raw_output: str,
    postprocessed_output: str,
    output_transform: str = "",
) -> InferencePass | None:
    """Mint one immutable pass. Gated off by default. Never raises."""
    if not enabled():
        return None
    try:
        from core.body.runtime_presence import current_instance_id

        ep = current_episode()
        prior = _EPISODE_PASSES.get()
        components = _components_from_messages(messages)
        # G5 M6, 2026-09-05. Verification binds to the SANITIZED frame — the
        # bytes actually transmitted — not to the pre-transform message object.
        # Bound to `messages`, a token removed inside a declared artifact still
        # reported "verified", and a token removed before it left the recorded
        # coordinates pointing at the wrong transmitted position.
        #
        # SCOPE, recorded because the stronger reading is tempting: this
        # establishes that the declared text is present in the frame that went
        # on the wire. It does NOT establish model token identity — what the
        # tokenizer produced, or that two frames tokenize alike. Token-level
        # equivalence is a separate and stronger witness, required where the
        # claim depends on it.
        # Absence of the authoritative transmitted frame is never evidence that
        # it equalled the original. With no wire frame there is nothing to
        # address components against, so none are attested and coverage says so.
        if sanitized_messages is None:
            declared = ()
            declared_coverage = DECLARED_COVERAGE_UNKNOWN
        else:
            declared = _verify_declared(sanitized_messages)
            declared_coverage = DECLARED_COVERAGE_WIRE_FRAME
        gw_hash = sha256_hex(canonical_json(messages))
        san_hash = ("" if sanitized_messages is None
                    else sha256_hex(canonical_json(sanitized_messages)))
        raw_hash = sha256_hex(raw_output)
        post_hash = sha256_hex(postprocessed_output)
        rec = InferencePass(
            schema_version=SCHEMA_VERSION,
            pass_id="ip_" + uuid.uuid4().hex[:16],
            runtime_instance_id=str(current_instance_id() or ""),
            episode_id=ep.episode_id if ep else "",
            episode_kind=ep.episode_kind if ep else EPISODE_UNKNOWN,
            purpose=str(purpose or ""),
            producer_id=str(producer_id or ""),
            priority=int(priority or 0),
            backend=str(backend or ""),
            coverage_scope=COVERAGE_GATEWAY_GOVERNED,
            model_requested=str(model_requested or ""),
            model_served=str(model_served or ""),
            gateway_input_sha256=gw_hash,
            sanitized_input_sha256=san_hash,
            wire_input_sha256=str(wire_input_sha256 or ""),
            input_transformation=str(input_transformation or ""),
            input_components=components,
            declared_components=declared,
            declared_coverage=declared_coverage,
            body_packet_sha256=str(body_packet_sha256 or ""),
            sampling=dict(sampling or {}),
            started_at_wall=started_at_wall,
            ended_at_wall=ended_at_wall,
            started_at_mono=float(started_at_mono),
            ended_at_mono=float(ended_at_mono),
            server_prompt_ms=server_prompt_ms,
            raw_output_sha256=raw_hash,
            postprocessed_output_sha256=post_hash,
            output_transformation=("" if raw_hash == post_hash else output_transform or "strip_special_tokens"),
            output_chars=len(postprocessed_output or ""),
        )
        edges = _resolve_parents(components, prior or [])
        if edges:
            rec = replace(
                rec,
                parent_pass_ids=tuple(e.parent_pass_id for e in edges),
                parent_evidence=edges,
            )
        if prior is not None:
            prior.append(rec)
        _append(rec.to_dict())
        logger.info(
            "inference_pass pass_id=%s episode=%s kind=%s purpose=%s "
            "producer=%s served=%s "
            "gw=%s wire=%s raw_out=%s post_out=%s parents=%d in_tx=%s out_tx=%s",
            rec.pass_id, rec.episode_id, rec.episode_kind, rec.purpose,
            rec.producer_id or "-",
            rec.model_served or "-", gw_hash[:12], rec.wire_input_sha256[:12],
            raw_hash[:12], post_hash[:12], len(rec.parent_pass_ids),
            rec.input_transformation or "-", rec.output_transformation or "-",
        )
        return rec
    except Exception:  # pragma: no cover - ancestry must never break a call
        logger.debug("inference pass record skipped", exc_info=True)
        return None


def attach_descendants(pass_id: str, call_ids) -> None:
    """Record that PARSING this pass's output produced these tool calls.

    Called by the producer that turns output text into actions — artifact
    flow, not timing. Appends an amendment row; the original pass row is
    never rewritten.
    """
    if not enabled() or not pass_id:
        return
    try:
        ids = tuple(str(c) for c in (call_ids or []) if c)
        if not ids:
            return
        _append({"schema_version": SCHEMA_VERSION, "amendment": "descendants",
                 "pass_id": str(pass_id), "descendants": list(ids)})
    except Exception:  # pragma: no cover
        logger.debug("descendant attach skipped", exc_info=True)
