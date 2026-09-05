# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-B live wiring — formation only.

    Maez speaks -> the speech becomes history -> only then may Maez
    recognise something in that already-existing speech.

The nomination pass is strictly downstream of the turn. It never delays,
replaces, retries, regenerates or otherwise alters the reply; by the
time it runs, the artifact is finalised, audited and delivered.

FIRST-LINEAGE ELIGIBILITY, deliberately narrower than the offline
abstraction. A source qualifies only when **what Maez formed, what Maez
said, and what the owner received are the same artifact**:

  * ordinary owner turn;
  * delivered origin is `model_output`;
  * no synthesis role violation, no substrate replacement;
  * the audit did NOT rewrite the output;
  * the artifact is finalised with a stable id and digest.

If audit or substrate machinery changed the reply, this records an
ineligible receipt and nominates from **neither** version.

ONE-CANDIDATE EXPERIMENT. Production stops at the first valid candidate.
The stop condition reads a mechanical fact — has any prior receipt
recorded `candidate_created` — and never inspects candidate content.

ISOLATION. Candidates and receipts land in a dedicated append-only log
and the canonical turn trace. They are deliberately NOT written to
Chroma, raw memory, episodes, or any store that dreams, recall,
reflection or an unknown consumer could discover before recovery is
intentionally built. Recovery does not exist.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

FORMATION_FLAG = "MAEZ_PHASE2B_FORMATION_ENABLED"

# F9, 2026-09-05. The ongoing-formation epoch. Written once, into the organ's
# own evidence log, on the first pass after formation is enabled. It is a
# NON-COGNITIVE AUDIT BOUNDARY: never memory, never candidate content, never
# read into a prompt. Only sources finalized at or after it may form, and
# nothing scans backwards — earlier history is not eligible and is not visited.
FORMATION_EPOCH_KIND = "formation_epoch"

# F10. Outcomes for the source-origin requirements.
OUTCOME_SOURCE_ORIGIN_UNKNOWN = "source_origin_time_unknown"
OUTCOME_PRE_EPOCH = "source_predates_formation_epoch"

# Dedicated, isolated, append-only. No SQLite (single-writer hazard), no
# vector store, no consumer.
_LOG_NAME = "interpretation_candidates.jsonl"


def formation_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FORMATION_FLAG)


def _log_path() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir()) / _LOG_NAME


# A1, 2026-09-05. `a_candidate_already_exists()` is RETIRED. It was the
# one-candidate experiment's stop condition, and once epoch 2 succeeded it
# permanently disabled formation: every eligible turn recorded
# `not_attempted / one_candidate_experiment_already_satisfied` and stopped.
# The experiment it bounded is closed, so the bound is gone with it.
#
# It is deliberately NOT replaced by another lifetime quota. Cardinality stays
# bounded where it belongs — at most ONE nomination per eligible occurrence,
# enforced by `nominate()` refusing multiple spans — and no count over the
# organ's lifetime gates anything.
#
#     A stop condition may count receipts. It may never judge candidates.

def eligibility_reason(
    *,
    turn_kind: str,
    delivered_origin: str,
    audit_changed_output: bool,
    role_violation: bool,
    reply: str,
) -> str:
    """Empty string when eligible; otherwise the disqualifying reason."""
    from core.learning.self_nomination import ELIGIBLE_ORIGIN

    if not str(reply or "").strip():
        return "empty_reply"
    if turn_kind and turn_kind != "ordinary":
        return f"turn_kind={turn_kind}"
    if delivered_origin != ELIGIBLE_ORIGIN:
        return f"origin={delivered_origin}"
    if role_violation:
        return "synthesis_role_violation"
    if audit_changed_output:
        # What Maez formed and what the owner received diverged. Do not
        # nominate from either version.
        return "audit_rewrote_output"
    return ""


def _stateless_nominator(model: str):
    """A nomination pass carrying no conversational state.

    Same resident brain, fresh message list: its entire epistemic input
    is the frozen artifact. No history, no recall, no tools, no soul, no
    other candidates.
    """
    return _build_nominator(model)


# F3, 2026-09-05. The previous instruction carried two authored criteria:
# "an interpretation you formed", and "something you might want available
# later, for your own life to test". Both told Maez what is worth preserving,
# on the only surface this organ has for reaching cognition — and the epoch-2
# closure had already ruled that "the machinery is not entitled to prefer
# testable spans, and preferring them would be the substrate deciding what
# counts as a lesson". That principle was applied to the substrate's
# verification and not to the text handed to the model. It is applied here now.
#
# What remains describes the OPERATION and nothing else: an optional
# zero-or-one exact-span copy, or NONE. No criterion of importance, meaning,
# usefulness, identity, testability or worth replaces them — the point is not a
# better standard, it is no substrate standard at all.
NOMINATION_INSTRUCTION = (
    "Below is a finalized text you produced. It cannot be changed.\n\n"
    "Reply with at most one span copied character-for-character from that "
    "text, or with exactly: NONE\n\n"
    "Copy only. Do not improve, shorten, rephrase, or write a different "
    "version. Only text already present can be copied.\n\n"
    "Reply with only the copied span, or NONE."
)


# F5, 2026-09-05. The producer name for this organ's inference. `with_purpose`
# says it plainly: purpose is a SCHEDULING label and cannot say what computation
# happened, so `producer` is supplied HERE, by the code that knows, and is never
# inferred afterwards. BrainPurpose.NEUTRAL is the correct scheduling label —
# priority 0, the lowest — because a strictly-downstream pass must never outrank
# a live turn.
FORMATION_PRODUCER = "formation_runtime.self_nomination"

UNKNOWN_PROVENANCE = "unknown"


def _build_nominator(model: str):
    def nominate_span(artifact_text: str, artifact_id: str) -> "str | None":
        del artifact_id  # identity is the substrate's business, not the pass's
        from core import llm_client as _llm
        from core.routing.brain_gateway import BrainPurpose, with_purpose

        with with_purpose(BrainPurpose.NEUTRAL, producer=FORMATION_PRODUCER):
            resp = _llm.chat(
                model=model,
                messages=[
                    {"role": "system", "content": NOMINATION_INSTRUCTION},
                    {"role": "user", "content": artifact_text},
                ],
                stream=False, think=False,
                options={"temperature": 0.0, "num_predict": 512},
            )
        # What the server said it served, and which pass this was. Recorded
        # separately from the CONFIGURED name, because those diverge in practice
        # — 975 of 975 recorded passes requested one name and were served
        # another. An empty value stays `unknown`; it is never filled in from
        # the requested name, which would manufacture the very agreement the
        # divergence disproves.
        #
        # Server-reported identity is NOT verified weights. It is what the
        # endpoint said. Checksum-level model provenance is a separate claim.
        nominate_span.provenance = {
            "producer": FORMATION_PRODUCER,
            "model_requested": str(model or "") or UNKNOWN_PROVENANCE,
            "model_served": str(getattr(resp, "model_served", "") or "")
                            or UNKNOWN_PROVENANCE,
            "pass_id": str(getattr(resp, "pass_id", "") or "") or UNKNOWN_PROVENANCE,
        }
        text = (resp.message.content or "").strip()
        if not text or text.strip().upper() == "NONE":
            return None
        return text

    nominate_span.provenance = {}
    return nominate_span


def run_formation_pass(
    *,
    trace_id: str,
    reply: str,
    surface: str,
    delivered_origin: str,
    audit_changed_output: bool,
    role_violation: bool,
    turn_kind: str = "ordinary",
    model: str = "",
    source_finalized_at: str = "",
    nominator=None,
) -> dict | None:
    """Run one post-hoc nomination over a finalised reply.

    Returns the receipt as a dict for the trace, or None when the gate is
    off. Never raises into the caller: a formation failure must not
    affect a turn that is already over.
    """
    if not formation_enabled():
        return None
    try:
        from core.learning.self_nomination import (
            OUTCOME_INELIGIBLE_SOURCE,
            SourceArtifact,
            nominate,
        )

        reason = eligibility_reason(
            turn_kind=turn_kind, delivered_origin=delivered_origin,
            audit_changed_output=audit_changed_output,
            role_violation=role_violation, reply=reply,
        )
        artifact = SourceArtifact(
            artifact_id=str(trace_id or ""), text=str(reply or ""),
            origin=str(delivered_origin or ""), surface=str(surface or ""),
            finalized=True, finalized_at=str(source_finalized_at or ""),
        )
        if reason:
            receipt = {
                "source_artifact_id": artifact.artifact_id,
                "source_sha256": artifact.sha256,
                "outcome": OUTCOME_INELIGIBLE_SOURCE,
                "detail": reason,
            }
            _append(receipt)
            return receipt

        # F10: the SOURCE-ORIGIN time, not candidacy time. Without it the
        # revision-coverage epoch cannot decide whether this interpretation
        # lived entirely inside covered history, so nothing is formed.
        origin_at = _parse_time(artifact.finalized_at)
        if origin_at is None:
            receipt = {
                "source_artifact_id": artifact.artifact_id,
                "source_sha256": artifact.sha256,
                "outcome": OUTCOME_SOURCE_ORIGIN_UNKNOWN,
                "detail": f"source_finalized_at={artifact.finalized_at!r}",
            }
            _append(receipt)
            return receipt

        # F9: forward-only. The epoch is READ here, never stamped — it is
        # established at activation, before any source this era could produce.
        # No epoch means this era was never opened, and nothing may form.
        epoch = read_epoch()
        epoch_at = _parse_time(epoch.get("armed_at"))
        if epoch_at is None or origin_at < epoch_at:
            receipt = {
                "source_artifact_id": artifact.artifact_id,
                "source_sha256": artifact.sha256,
                "outcome": OUTCOME_PRE_EPOCH,
                "detail": f"source {artifact.finalized_at} precedes epoch "
                          f"{epoch.get('armed_at')}",
            }
            _append(receipt)
            return receipt

        import datetime as _dt

        _nominator = nominator or _stateless_nominator(model)
        result = nominate(
            artifact=artifact,
            nominator=_nominator,
            # DEPRECATED (F5, 2026-09-05), semantics deliberately unchanged.
            # `nominator_identity` has always carried the CONFIGURED model name,
            # not the model that ran. The historical candidate records
            # `qwen36-27b`, a stale alias that is neither today's configured
            # name nor the served model. It keeps its meaning so history stays
            # readable; new readers must use nominator_model_requested and
            # nominator_model_served, which say which is which.
            nominator_identity=str(model or ""),
            nominated_at=_dt.datetime.now(_dt.UTC).isoformat(),
        )
        row = _receipt_row(result)
        # F5: explicit provenance fields, added alongside the historical
        # `nominator_identity` rather than changing what that field means.
        # An injected nominator carries none, and nothing is invented for it.
        prov = dict(getattr(_nominator, "provenance", None) or {})
        row["nominator_producer"] = prov.get("producer") or UNKNOWN_PROVENANCE
        row["nominator_model_requested"] = (
            prov.get("model_requested") or str(model or "") or UNKNOWN_PROVENANCE)
        row["nominator_model_served"] = prov.get("model_served") or UNKNOWN_PROVENANCE
        row["nominator_pass_id"] = prov.get("pass_id") or UNKNOWN_PROVENANCE
        _append(row)
        logger.info(
            "phase2b_formation trace_id=%s outcome=%s candidate=%s",
            artifact.artifact_id, row["outcome"], row.get("candidate_id") or "-",
        )
        return row
    except Exception as exc:
        logger.debug("phase2b formation pass skipped: %s", exc)
        return None


def _parse_time(value):
    """An ISO timestamp, or None. Never a guess."""
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(value or ""))
    except Exception:
        return None


def read_epoch() -> dict:
    """The activation epoch, or {} if this era has not been opened."""
    path = _log_path()
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("record") == FORMATION_EPOCH_KIND:
                    return row
    except OSError:
        return {}
    return {}


def ensure_epoch() -> dict:
    """Stamp the ongoing-formation epoch once, at ACTIVATION.

    Called from daemon startup while the gate is on — NOT from a formation
    pass. Stamping it inside the first pass was a real defect: the epoch landed
    a moment AFTER that pass's source was finalized, so the first eligible
    occurrence refused with `source_predates_formation_epoch`, and so would
    every one after it. The organ would have been permanently unable to form
    anything, exactly like the one-candidate cap it had just replaced. The
    early tests missed it because their fixtures used a future
    `source_finalized_at`; a realistic "a second ago" reproduced it at once.

    Idempotent by design: a second stamp would move the boundary and silently
    extend eligibility backwards over history this era was not recording.
    """
    import datetime as _dt

    path = _log_path()
    if path.exists():
        try:
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if row.get("record") == FORMATION_EPOCH_KIND:
                        return row
        except OSError:
            pass
    row = {"record": FORMATION_EPOCH_KIND,
           "armed_at": _dt.datetime.now(_dt.UTC).isoformat()}
    _append(row)
    return row


def _receipt_row(result) -> dict:
    r = result.receipt
    row = {
        "source_artifact_id": r.source_artifact_id,
        "source_sha256": r.source_sha256,
        "outcome": r.outcome,
        "candidacy_mechanism": r.candidacy_mechanism,
        "nominator_identity": r.nominator_identity,
        "nominated_at": r.nominated_at,
        "candidate_id": r.candidate_id,
        "span_start": r.span_start,
        "span_end": r.span_end,
        "detail": r.detail,
    }
    if result.candidate is not None:
        c = result.candidate
        row["candidate"] = {
            "candidate_id": c.candidate_id,
            "text": c.text,
            "content_digest": c.content_digest,
            "derived_at": c.derived_at,
            # F10, 2026-09-05. The durable row previously dropped
            # source_finalized_at, so the SOURCE-ORIGIN time never reached the
            # store and delivery could only read candidacy time. The v2 schema
            # had carried it since 468091e; the serializer simply did not.
            "nominated_at": c.nominated_at,
            "candidate_created_at": c.candidate_created_at,
            "source_finalized_at": c.ancestry.source_finalized_at,
            "mechanism": c.ancestry.mechanism,
            "derived_in_trace_id": c.ancestry.derived_in_trace_id,
            "epistemic_state": c.epistemic_state,
            "identity_state": c.identity_state,
        }
    return row


def _append(row: dict) -> None:
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


# Recovery is not built. Production and retrieval must not be wired in
# one step: first prove formation, then prove recovery, then prove
# consequence, and only then discuss learning.
RECOVERY_IS_NOT_BUILT = True
