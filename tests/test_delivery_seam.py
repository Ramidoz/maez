# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Candidate Delivery activation — the seam that carries an envelope into cognition.

    Delivery changes WHAT ACCOMPANIES an already-selected candidate,
    never WHICH candidate is selected.

It consumes the identity C1 already nominated. It never ranks, scores,
searches or re-selects, and it cannot reach a store.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from core.cognition.delivery_seam import (
    DELIVERY_FLAG,
    deliver_nominated,
    enabled_by_env,
)

ROOT = Path(__file__).resolve().parents[1]
CID = "ic-6f026a7b8581"


def _receipt(**kw):
    r = dict(enumerated_at_stage="pre_planner_percept", percept_trace_id="update:259480384",
             percept_text_sha256="a" * 64, corpus_cutoff="2026-09-04T16:09:33+00:00",
             recognizer="R-lex", candidate_count=1, coverage="complete",
             nominations=[{"artifact_id": CID, "score": 0.0, "rank": 1,
                           "has_revision_ancestry": False}])
    r.update(kw)
    return r


# 2026-09-05, G3 repair. The old fixture built a row with `detail: ""` and a
# `candidate` carrying NO text at all — the exact shape that produced seventeen
# deliveries saying "content: not recorded in the candidate store". A fixture
# that cannot express the content cannot catch its absence, so the canonical
# text is real here and its digest is computed from it.
def _canonical_digest(aid, text):
    """C1: the producer's contract, never a restated sha256(text).

    Fixtures that hand-authored a plain text hash were how the invented
    convention went unnoticed — they agreed with the verifier instead of the
    store.
    """
    from core.learning.interpretation_candidate import _digest
    return _digest({"candidate_id": aid, "text": text})


TEXT = "the owner said the reboot mattered because the session was mid-write"
DIGEST = _canonical_digest(CID, TEXT)


def _rows():
    return [{"outcome": "candidate_created", "candidate_id": CID, "detail": "",
             "nominated_at": "2026-08-31T21:58:59.924606+00:00",
             "nominator_identity": "qwen36-27b",
             "source_artifact_id": "cd7bbc63fc38d8adbb0e6be0",
             "candidate": {"candidate_id": CID, "content_digest": DIGEST,
                           "text": TEXT,
                           "derived_at": "2026-08-31T21:58:59.924606+00:00",
                           "epistemic_state": "unadjudicated"}}]


def _snapshot():
    from core.cognition.nominated_snapshot import freeze_selected
    return freeze_selected(artifact_id=CID, canonical_row=_rows()[0])


def _deliver(**kw):
    """Delivery now consumes the frozen snapshot recognition bound in."""
    _MISSING = object()
    inject = kw.pop("inject_snapshot", True)
    receipt = kw.pop("receipt", _MISSING)
    if receipt is _MISSING:
        receipt = _receipt()
    if inject and receipt and "_selected_snapshot" not in receipt:
        receipt = dict(receipt, _selected_snapshot=_snapshot().to_dict())
    args = dict(receipt=receipt, sink_path=None,
                revision_lookup=lambda _a: [])
    args.update(kw)
    args.pop("candidate_rows", None)      # the rows no longer cross this seam
    return deliver_nominated(**args)


# ---------------- it consumes the nomination; it does not select ----------------

def test_delivery_consumes_the_exact_identity_c1_nominated():
    out = _deliver()
    assert out["receipt"]["nominated_artifact_id"] == CID
    assert out["receipt"]["nomination"] == {"artifact_id": CID, "rank": 1, "score": 0.0}


def test_the_delivery_receipt_joins_back_to_the_c1_receipt():
    out = _deliver()
    for k in ("percept_trace_id", "percept_text_sha256", "recognizer"):
        assert out["receipt"][k] == _receipt()[k]


def test_no_nomination_means_no_delivery():
    assert _deliver(receipt=_receipt(nominations=[])) is None
    assert _deliver(receipt=None) is None


def test_an_identity_with_no_frozen_snapshot_is_refused_not_searched_for():
    """2026-09-05: rows no longer cross this seam, so "absent from the pool"
    is now "recognition froze nothing". The refusal must not become a lookup."""
    out = _deliver(receipt=_receipt(), inject_snapshot=False)
    assert out["packet"] == ""
    assert out["receipt"]["outcome"] == "unresolved_candidate"


def test_the_seam_cannot_rank_score_select_or_search():
    src = (ROOT / "core/cognition/delivery_seam.py").read_text()
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("rank", "score", "select", "search", "query", "sort", "retrieve", "embed"):
        assert not any(verb in n for n in names), f"{verb}-shaped function in the seam"
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
    for banned in ("chromadb", "sqlite3", "focused_cognition", "memory_manager",
                   "llm_client", "brain_gateway", "recovery_aperture"):
        assert not any(banned in m for m in imported), f"{banned} reachable from the seam"


# ---------------- what reaches the model ----------------

def test_the_packet_carries_the_candidate_and_its_envelope():
    p = _deliver()["packet"]
    assert CID in p
    assert DIGEST[:16] in p
    assert "qwen36-27b" in p, "the recorded producer travels"


def test_still_current_is_literally_unknown_in_the_packet():
    assert "still current: unknown" in _deliver()["packet"]


def test_explicit_unknown_provenance_and_trust_stay_visible():
    p = _deliver()["packet"]
    assert "provenance: unknown" in p
    assert "origin trust: unknown" in p, "an explicit unknown may never disappear"


def test_the_packet_states_both_standings_as_refused():
    p = _deliver()["packet"]
    assert "may be a causal root: no" in p
    assert "independently grounded evidence: no" in p


def test_a_mixed_container_gets_no_borrowed_whole_row_standing():
    from core.cognition.nominated_snapshot import freeze_selected
    snap = freeze_selected(artifact_id=CID,
                           canonical_row=dict(_rows()[0],
                                              source_type="telegram_exchange",
                                              provenance_source="user_utterance",
                                              trust_tier="lived"))
    out = _deliver(receipt=dict(_receipt(), _selected_snapshot=snap.to_dict()))
    assert out["receipt"]["may_be_causal_root"] is False
    assert out["receipt"]["is_independently_grounded_evidence"] is False
    assert "mixed_authorship" in out["packet"]


def test_no_segment_boundary_is_inferred_from_prose():
    src = (ROOT / "core/cognition/delivery_seam.py").read_text()
    for banned in (".split(", ".partition(", ".find(", ".index(", ".startswith(",
                   ".endswith(", "import re", "re.compile", "difflib", "Maez:"):
        assert banned not in src, f"the seam must not use {banned!r}"


# ---------------- R10 refusal survives activation ----------------

def test_revision_ancestry_without_its_envelope_refuses_delivery():
    r = _receipt(nominations=[{"artifact_id": CID, "score": 0.0, "rank": 1,
                               "has_revision_ancestry": True}])
    out = _deliver(receipt=r, revision_lookup=lambda _id: ())
    assert out["packet"] == ""
    assert out["receipt"]["outcome"] == "refused_r10"


def test_revision_ancestry_with_its_envelope_travels():
    r = _receipt(nominations=[{"artifact_id": CID, "score": 0.0, "rank": 1,
                               "has_revision_ancestry": True}])
    out = _deliver(receipt=r, revision_lookup=lambda _id: (
        {"revision_id": "rev-1", "relation_to_target": "qualifies"},))
    assert out["receipt"]["outcome"] == "delivered"
    assert "qualifies" in out["packet"]


# ---------------- activation is a runtime flag ----------------

def test_the_flag_is_off_by_default_and_explicit_when_on():
    assert DELIVERY_FLAG == "MAEZ_CANDIDATE_DELIVERY_ENABLED"
    assert enabled_by_env({}) is False
    assert enabled_by_env({DELIVERY_FLAG: "0"}) is False
    assert enabled_by_env({DELIVERY_FLAG: "1"}) is True


# ---------------- receipt persistence ----------------

def test_the_receipt_is_appended_without_persistence_state(tmp_path):
    sink = tmp_path / "candidate_delivery.jsonl"
    _deliver(sink_path=sink)
    _deliver(sink_path=sink)
    lines = sink.read_text().splitlines()
    assert len(lines) == 2
    for line in lines:
        row = json.loads(line)
        assert "persisted" not in row and "receipt_written" not in row
        assert row["nominated_artifact_id"] == CID
