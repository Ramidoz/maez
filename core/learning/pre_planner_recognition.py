# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C1-b — recognition at the actual pre-planner percept.

    Can recognition occur from the percept available BEFORE the action
    planner begins cognition?

That is the entire claim. Not whether the nominated memory is correct,
useful, subtle or causally influential — a poor nomination witnesses the
seam exactly as well as a good one.

C0 enumerated the same population DOWNSTREAM of the finalised reply, and
said so in its own receipt rather than letting a reader assume a
pre-cognition search had occurred. This moves that search to the real seam
and stamps the stage honestly.

    exhaustive SEARCH != exhaustive EXPOSURE

Nothing nominated here reaches the planner or synthesis prompt. The receipt
carries identities, scores and hashes; it never carries the percept text or
candidate text, because both already have their own authoritative life
records and duplicating them would make a later owner deletion incomplete.

Pre-registered at docs/superpowers/specs/2026-09-03-c1-recognition-PREREGISTRATION.md.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("maez")

PRE_PLANNER_FLAG = "MAEZ_C1B_PRE_PLANNER_RECOGNITION"

# The live witness destination is INJECTED by the real daemon at startup and
# is None everywhere else. Importing this module — or the daemon — grants no
# write authority over the evidence sink; only actually starting the daemon
# does. That is why this is not a computed default and not a pytest check:
# a harness that merely imports production code must not be able to write
# natural-looking receipts beside natural ones.
_LIVE_SINK = None


def set_live_sink(path) -> None:
    """Called once by the daemon's own startup. Never by a library import."""
    global _LIVE_SINK
    _LIVE_SINK = path


def live_sink():
    return _LIVE_SINK
_TOK = re.compile(r"[A-Za-z]{5,}")
_STOP = frozenset("""about above after again against because before being below between
both could during each further having their there these those through under until where
which while would should shall might really thing things actually maybe still""".split())


@dataclass(frozen=True)
class PerceptCandidate:
    artifact_id: str
    ts: str
    text: str = ""          # scored here; never leaves in a receipt


def _toks(text: str) -> set:
    return {t.lower() for t in _TOK.findall(text or "") if t.lower() not in _STOP}


def enabled_by_env() -> bool:
    return os.environ.get(PRE_PLANNER_FLAG, "").strip() in {"1", "true", "TRUE", "yes"}


# G4, 2026-09-05. Coverage is THREE-STATE plus an explicit failure state.
# `complete` may only be written when the reader actually knew the population.
# Nothing may derive `complete` from the absence of a known failure, and no
# consumer that propagates a coverage claim may promote `unknown` upward.
# G4 M2 as preregistered: population coverage is EXACTLY three states. It is an
# epistemic claim about how much of the population the reader knew.
COVERAGE_STATES = ("complete", "incomplete", "unknown")

# Operational status is an ORTHOGONAL dimension: whether this recognition ran.
# `failed` used to be a fourth coverage value, which conflated "the operation
# broke" with "we know the population is X" — and a broken operation knows
# NOTHING about the population, so its coverage must be `unknown`, never a state
# of its own that a consumer could read as informative.
OPERATION_STATES = ("ok", "failed")


from core.cognition.nominated_snapshot import (  # noqa: E402
    SnapshotRefused as _SnapshotRefused,
    freeze_selected as _freeze_selected,
)


def nominate_at_percept(*, percept_text: str, percept_trace_id: str, cutoff: str,
                        candidates, enabled: bool, sink_path, recognizer: str = "R-lex",
                        top_k: int = 5, revised_ids=None, population_known=None,
                        canonical_rows=None, unresolved=None):
    """Shadow recognition at the pre-planner seam. Returns a receipt or None.

    ``sink_path`` is a REQUIRED dependency, not a convenience default. A
    witness sink is an authority boundary: omitting it used to resolve to
    the live evidence file, so ordinary test runs of the inbound path wrote
    fixture receipts beside natural ones. A code path must not acquire
    authority to write into the live evidence sink by leaving out an
    argument. ``None`` means write nowhere, and the receipt says so.

    Never raises into the turn: every failure becomes an honest coverage
    state on the receipt instead of an exception.
    """
    if not enabled:
        return None
    receipt = {
        "enumerated_at_stage": "pre_planner_percept",
        "percept_trace_id": str(percept_trace_id or ""),
        "percept_text_sha256": hashlib.sha256((percept_text or "").encode()).hexdigest(),
        "corpus_cutoff": str(cutoff or ""),
        "recognizer": recognizer,
        "candidate_count": 0,
        "nominations": [],
        "coverage": "failed",
        # C2 R5: the exact bytes scored, witnessed by a CONTENT-ONLY hash that
        # is named apart from the canonical candidate digest on purpose.
        "input_witness": [],
        # C2 R3: rows the canonical contract refused, recorded rather than
        # silently dropped — an unscored candidate is a fact about the store.
        "unresolved": [dict(u) for u in (unresolved or ())],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        cands = list(candidates or [])
        receipt["candidate_count"] = len(cands)
        from core.cognition.nominated_snapshot import (
            recognition_input_sha256 as _input_sha,
        )

        receipt["input_witness"] = [
            {"artifact_id": c.artifact_id,
             "recognition_input_sha256": _input_sha(c.text),
             "input_chars": len(c.text or "")}
            for c in cands
        ]
        # The future may LABEL a case; it may never enter the candidate state.
        # A leaking pool is refused, not quietly filtered — silently dropping
        # the offending rows would let a broken boundary look like a clean run.
        if any((c.ts or "") >= (cutoff or "") for c in cands):
            receipt["coverage"] = "refused_leakage"
            _log_write(_write(receipt, sink_path))
            return receipt
        revised = set(revised_ids or ())
        cue = _toks(percept_text)
        df = {}
        for c in cands:
            for w in _toks(c.text):
                df[w] = df.get(w, 0) + 1
        n = max(1, len(cands))
        scored = []
        for c in cands:
            ct = _toks(c.text)
            s = sum(math.log(n / (1 + df.get(w, 0))) for w in (cue & ct))
            scored.append((s, c))
        scored.sort(key=lambda kv: (-kv[0], kv[1].artifact_id))
        receipt["nominations"] = [
            {"artifact_id": c.artifact_id, "score": float(s), "rank": i + 1,
             "has_revision_ancestry": c.artifact_id in revised}
            for i, (s, c) in enumerate(scored[:top_k])
        ]
        # The reader's own answer, propagated rather than assumed. `True` means
        # it read the whole store; `False` means a malformed tail or partial
        # read; `None` means it could not tell. The caller used to discard this
        # and the receipt said "complete" in all three cases.
        # Amendment A: recognition performs the SINGLE canonical candidate
        # read, and freezes what it selected. Delivery consumes this object and
        # never reopens the store, so a store that moves on after nomination
        # cannot change the selection.
        #
        # The snapshot travels under a leading-underscore key, which `_write`
        # strips: the interpretation text must not be copied into an audit
        # receipt. Only its identity and digests are bound there.
        if receipt["nominations"] and canonical_rows is not None:
            _top_id = str(receipt["nominations"][0].get("artifact_id") or "")
            _row = next((dict(r) for r in canonical_rows
                         if str(r.get("candidate_id") or "") == _top_id), None)
            if _row is not None:
                try:
                    _snap = _freeze_selected(artifact_id=_top_id,
                                             canonical_row=_row)
                    receipt["_selected_snapshot"] = _snap.to_dict()
                    receipt["selection_binding"] = _snap.binding()
                except _SnapshotRefused as _e:
                    # A candidate that cannot be frozen is not delivered. The
                    # refusal is recorded rather than dropped.
                    receipt["selection_refused"] = str(_e)
        receipt["operation"] = "ok"
        receipt["coverage"] = (
            "complete" if population_known is True
            else "incomplete" if population_known is False
            else "unknown"
        )
    except Exception:
        logger.debug("pre-planner recognition skipped", exc_info=True)
        # Orthogonal dimensions: the OPERATION failed, and because it failed the
        # population is UNKNOWN. Coverage never carries the failure itself.
        receipt["operation"] = "failed"
        receipt["coverage"] = "unknown"
    _log_write(_write(receipt, sink_path))
    return receipt


def _persistable(receipt: dict) -> dict:
    """Receipt minus in-memory-only keys.

    Leading-underscore keys carry objects that must not become a second
    authoritative copy of the interpretation — the frozen snapshot in
    particular. Identity and digests are bound in `selection_binding`, which
    does persist.
    """
    return {k: v for k, v in receipt.items() if not k.startswith("_")}


def _write(receipt: dict, sink_path) -> dict:
    """Append the receipt and report persistence OUT OF BAND.

    A record cannot truthfully attest to the success of the write that
    creates that same record: serialising a "persisted" field necessarily
    happens before the append that would make it true. The durable receipt
    therefore claims nothing about its own storage, and persistence is
    proved by the write artifact — the line and its hash — or by a later
    acknowledgement referencing that hash.

    Returns ``{persisted, line_sha256, sink}``. None means write nowhere.
    """
    if sink_path is None:
        return {"persisted": False, "line_sha256": "", "sink": ""}
    line = json.dumps(_persistable(receipt), sort_keys=True)
    try:
        p = Path(sink_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as h:
            h.write(line + "\n")
        return {"persisted": True,
                "line_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest(),
                "sink": str(p)}
    except Exception:  # pragma: no cover - a receipt must never break a turn
        logger.debug("pre-planner receipt unwritable", exc_info=True)
        return {"persisted": False, "line_sha256": "", "sink": str(sink_path)}


def _log_write(result: dict) -> None:
    if result.get("persisted"):
        logger.debug("c1b receipt persisted line=%s", result.get("line_sha256", "")[:16])
