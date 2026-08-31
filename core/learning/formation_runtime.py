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

# Dedicated, isolated, append-only. No SQLite (single-writer hazard), no
# vector store, no consumer.
_LOG_NAME = "interpretation_candidates.jsonl"


def formation_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FORMATION_FLAG)


def _log_path() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir()) / _LOG_NAME


def a_candidate_already_exists() -> bool:
    """The one-candidate stop condition.

    Mechanical and content-blind: it asks only whether a prior receipt
    recorded `candidate_created`.
    """
    from core.learning.self_nomination import OUTCOME_CANDIDATE_CREATED

    path = _log_path()
    if not path.exists():
        return False
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("outcome") == OUTCOME_CANDIDATE_CREATED:
                    return True
    except OSError:
        return False
    return False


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
    instruction = (
        "Below is something you already said, exactly as it was "
        "delivered. It is finished and cannot be changed.\n\n"
        "If it already contains an interpretation you formed — something "
        "you might want available later, for your own life to test — "
        "reply with that span copied character-for-character from the "
        "text below.\n\n"
        "Do not improve it, shorten it, rephrase it, or write a better "
        "version. Only text that is already there can be copied.\n\n"
        "If there is no such interpretation in it, reply with exactly: "
        "NONE\n\n"
        "Reply with only the copied span, or NONE."
    )

    def nominate_span(artifact_text: str, artifact_id: str) -> "str | None":
        del artifact_id  # identity is the substrate's business, not the pass's
        from core import llm_client as _llm

        resp = _llm.chat(
            model=model,
            messages=[
                {"role": "system", "content": instruction},
                {"role": "user", "content": artifact_text},
            ],
            stream=False, think=False,
            options={"temperature": 0.0, "num_predict": 512},
        )
        text = (resp.message.content or "").strip()
        if not text or text.strip().upper() == "NONE":
            return None
        return text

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
            finalized=True,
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

        if a_candidate_already_exists():
            # One-candidate experiment: stop producing, keep receipting.
            receipt = {
                "source_artifact_id": artifact.artifact_id,
                "source_sha256": artifact.sha256,
                "outcome": "not_attempted",
                "detail": "one_candidate_experiment_already_satisfied",
            }
            _append(receipt)
            return receipt

        import datetime as _dt

        result = nominate(
            artifact=artifact,
            nominator=nominator or _stateless_nominator(model),
            nominator_identity=str(model or ""),
            nominated_at=_dt.datetime.now(_dt.UTC).isoformat(),
        )
        row = _receipt_row(result)
        _append(row)
        logger.info(
            "phase2b_formation trace_id=%s outcome=%s candidate=%s",
            artifact.artifact_id, row["outcome"], row.get("candidate_id") or "-",
        )
        return row
    except Exception as exc:
        logger.debug("phase2b formation pass skipped: %s", exc)
        return None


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
