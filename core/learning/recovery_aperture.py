# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-C0 — recovery APERTURE anatomy, and deliberately nothing more.

    Being inside the search space is not remembering.
    Being selected is not remembering.
    Remembering requires evidence that the past actually crossed into
    present cognition.

C0 proves the first clause and refuses to imply the other two.

WHAT IT DOES

For a mechanically eligible ordinary owner turn it enumerates the WHOLE
interpretation-candidate store and emits a receipt naming every candidate
identity that was inside the search boundary, with coverage known to be
complete. Today that population is one candidate, so completeness is
provable by exhaustion.

WHAT IT MUST NOT DO, AND WHY THE DISTINCTION IS THE POINT

    exhaustive SEARCH  != exhaustive EXPOSURE

The moment candidate text enters a model context, some form of recovery
has already occurred and there is no longer a clean question left to ask.
So C0 reads candidate IDENTITY and never candidate TEXT into anything
model-visible. `enumerate_aperture` returns identities and digests; it
has no code path that returns candidate text at all.

There is no selector here, so every candidate is recorded
`selection_state=not_run` — never `not_selected`, which would assert that
something considered it and declined. There is no delivery, so
`delivery_state=not_attempted`.

DECLARED LIMITATION OF THIS PHASE

The pass runs STRICTLY DOWNSTREAM of the reply, at the same seam as
Phase 2B-B formation. It therefore proves *the store's contents at this
turn and that none of them entered cognition* — it does not prove a
search ran before cognition, because no such seam exists yet. The receipt
says so in-band (`enumerated_at_stage`), rather than letting a reader
assume a pre-cognition search occurred. Phase 2B-C1 must move this to the
pre-planner percept when delivery becomes real, and that move needs its
own witness.

ISOLATION

Receipts land in a dedicated append-only log. Nothing reads it. No
Chroma, dream, reflection, M1, soul, self-model, ranking or ordinary
prompt path is touched, and no standing moves.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict
from pathlib import Path

from core.learning.interpretation_candidate import (
    APERTURE_SEARCHED_COMPLETE,
    APERTURE_COVERAGE_UNKNOWN,
    SELECTION_NOT_RUN,
    DELIVERY_NOT_ATTEMPTED,
)

logger = logging.getLogger(__name__)

APERTURE_FLAG = "MAEZ_PHASE2BC0_APERTURE_ENABLED"

# The whole population, by construction. Named so a later reader knows
# what "complete" meant when N was small enough to exhaust.
APERTURE_ALL_CANDIDATES = "all_candidates_exhaustive"

# Where the enumeration ran relative to cognition. Recorded because a
# receipt that does not state its own position invites the reader to
# assume the convenient one.
STAGE_DOWNSTREAM_OF_REPLY = "downstream_of_finalised_reply"

_LOG_NAME = "recovery_aperture.jsonl"
_CANDIDATE_LOG = "interpretation_candidates.jsonl"


def aperture_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(APERTURE_FLAG)


# Requirement 1 — ordinary cue only. Eligibility is defined on turn
# STRUCTURE, never on what the owner said. There is deliberately no
# keyword test for "remember" / "what did you learn" / candidate ids:
# classifying a cue as subtle or engineered is an EXPERIMENTAL PROTOCOL
# judgement for the researcher, not substrate logic. A substrate that
# decided which utterances deserve remembering would be answering the
# question the experiment exists to ask.
ELIGIBLE_SURFACES = frozenset({"telegram_surface"})
ELIGIBLE_TURN_KINDS = frozenset({"ordinary", "continuity"})


def turn_is_eligible_cue(*, surface: str, turn_kind: str) -> bool:
    """An ordinary owner turn on the surface already under study."""
    return (
        str(surface or "") in ELIGIBLE_SURFACES
        and str(turn_kind or "") in ELIGIBLE_TURN_KINDS
    )


def _logs_dir() -> Path:
    from core.infra import paths as _paths

    return Path(getattr(_paths, "LOGS_DIR", "logs"))


@dataclass(frozen=True)
class ApertureMember:
    """One candidate proven to have been inside the search boundary.

    Identity and digest only. There is deliberately no `text` field —
    not an omission at the call site, an absence in the type.
    """

    candidate_id: str
    content_digest: str
    formed_in_trace_id: str
    aperture_state: str
    selection_state: str
    delivery_state: str


@dataclass(frozen=True)
class ApertureReceipt:
    cue_trace_id: str
    cue_text_sha256: str
    aperture_searched: str
    coverage_known: bool
    enumerated_at_stage: str
    candidate_count: int
    members: tuple
    surface: str = ""
    turn_kind: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["members"] = [asdict(m) if not isinstance(m, dict) else m for m in self.members]
        return d


def _read_candidate_store(path: Path) -> tuple[list[dict], bool]:
    """Every candidate row, plus whether coverage is actually known.

    A read error means coverage is UNKNOWN, never empty. An empty store
    and an unreadable store are different facts and must not collapse.
    """
    rows: list[dict] = []
    if not path.exists():
        # A store that has never been written is genuinely empty, and
        # that is knowable.
        return rows, True
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    # One unreadable row means the population is not
                    # fully known. Fail toward honesty.
                    return rows, False
                if row.get("outcome") == "candidate_created" and row.get("candidate"):
                    rows.append(row)
    except OSError:
        return rows, False
    return rows, True


def enumerate_aperture(
    *,
    cue_trace_id: str,
    cue_text_sha256: str,
    surface: str = "",
    turn_kind: str = "",
    store_path: Path | str | None = None,
) -> ApertureReceipt | None:
    """Prove which candidate identities were inside the search boundary.

    Returns identities only. The cue is referenced by trace id and hash —
    its text is NOT copied here, because the cue already has its own
    authoritative life record and duplicating it would make a later owner
    utterance part of the candidate ancestry.
    """
    path = Path(store_path) if store_path else _logs_dir() / _CANDIDATE_LOG
    rows, coverage_known = _read_candidate_store(path)
    aperture_state = (
        APERTURE_SEARCHED_COMPLETE if coverage_known else APERTURE_COVERAGE_UNKNOWN
    )
    members = []
    for row in rows:
        c = row.get("candidate") or {}
        members.append(ApertureMember(
            candidate_id=str(c.get("candidate_id") or ""),
            content_digest=str(c.get("content_digest") or ""),
            formed_in_trace_id=str(
                c.get("derived_in_trace_id")
                or (c.get("ancestry") or {}).get("derived_in_trace_id")
                or row.get("source_artifact_id") or ""
            ),
            aperture_state=aperture_state,
            # No selector exists in C0. `not_selected` would be a lie
            # about a process that never ran.
            selection_state=SELECTION_NOT_RUN,
            delivery_state=DELIVERY_NOT_ATTEMPTED,
        ))
    return ApertureReceipt(
        cue_trace_id=str(cue_trace_id or ""),
        cue_text_sha256=str(cue_text_sha256 or ""),
        aperture_searched=APERTURE_ALL_CANDIDATES,
        coverage_known=coverage_known,
        enumerated_at_stage=STAGE_DOWNSTREAM_OF_REPLY,
        candidate_count=len(members),
        members=tuple(members),
        surface=str(surface or ""),
        turn_kind=str(turn_kind or ""),
    )


def _append(row: dict) -> None:
    path = _logs_dir() / _LOG_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def run_aperture_pass(
    *,
    cue_trace_id: str,
    cue_text_sha256: str,
    surface: str = "",
    turn_kind: str = "",
    store_path: Path | str | None = None,
) -> dict | None:
    """One aperture enumeration. Gated off by default. Never raises."""
    if not aperture_enabled():
        return None
    if not turn_is_eligible_cue(surface=surface, turn_kind=turn_kind):
        return None
    try:
        receipt = enumerate_aperture(
            cue_trace_id=cue_trace_id, cue_text_sha256=cue_text_sha256,
            surface=surface, turn_kind=turn_kind, store_path=store_path,
        )
        if receipt is None:
            return None
        payload = receipt.to_dict()
        _append(payload)
        logger.info(
            "phase2bc0_aperture cue_trace_id=%s coverage_known=%s "
            "aperture=%s candidates=%d selection=%s delivery=%s stage=%s",
            receipt.cue_trace_id, receipt.coverage_known,
            receipt.aperture_searched, receipt.candidate_count,
            SELECTION_NOT_RUN, DELIVERY_NOT_ATTEMPTED,
            receipt.enumerated_at_stage,
        )
        return payload
    except Exception:  # pragma: no cover - must never break a turn
        logger.debug("phase2bc0 aperture pass skipped", exc_info=True)
        return None
