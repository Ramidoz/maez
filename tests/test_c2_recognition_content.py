# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C2 — recognition consumes canonical candidate content.

    Recognition must consume the same canonical artifact contract as Delivery,
    not independently learn candidate schema semantics.

Every fixture is built by calling the real producer. No digest is restated.
"""
import ast
import hashlib
import json
import pathlib

import pytest

from core.learning.interpretation_candidate import intake

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = "the reboot mattered because the session was mid-write"
AID = "ic-abc123456789"
T = "2099-01-01T00:00:00+00:00"


def _produced(text=TEXT, aid=AID):
    return intake(candidate_id=aid, text=text, derived_at=T, nominated_at=T,
                  candidate_created_at=T, source_finalized_at=T,
                  mechanism="posthoc_extractive_self_nomination",
                  derived_in_trace_id="t-1", evidence_surface="telegram_surface")


def _row(c, detail=""):
    return {"outcome": "candidate_created", "candidate_id": c.candidate_id,
            "detail": detail, "nominated_at": c.nominated_at,
            "nominator_identity": "qwen36-35b-sft", "source_artifact_id": "t-1",
            "source_type": "telegram_exchange",
            "provenance_source": "user_utterance", "trust_tier": "lived",
            "candidate": {"candidate_id": c.candidate_id, "text": c.text,
                          "content_digest": c.content_digest,
                          "derived_at": c.derived_at,
                          "source_finalized_at": c.ancestry.source_finalized_at}}


def _admit(rows):
    from core.cognition.nominated_snapshot import admit_candidates
    return admit_candidates(rows)


# ------------------------------------------------------------ R1 / control 1

def test_c2_1_recognition_receives_the_exact_canonical_text():
    admitted, unresolved = _admit([_row(_produced())])
    assert not unresolved
    snap, row = admitted[0]
    assert snap.text == TEXT
    assert hashlib.sha256(snap.text.encode()).hexdigest() == \
        hashlib.sha256(TEXT.encode()).hexdigest()


def test_c2_1b_the_live_mapping_feeds_canonical_text_to_recognition():
    """End to end through the real recognition entry point."""
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    admitted, unresolved = _admit([_row(_produced())])
    percepts = [PerceptCandidate(artifact_id=s.artifact_id,
                                 ts=str(r.get("nominated_at") or ""), text=s.text)
                for s, r in admitted]
    assert percepts[0].text == TEXT
    r = nominate_at_percept(
        percept_text="what happened during the reboot?",
        percept_trace_id="t-live", cutoff="2100-01-01T00:00:00+00:00",
        candidates=percepts, enabled=True, sink_path=None,
        population_known=True, canonical_rows=[_row(_produced())],
        unresolved=unresolved)
    assert r["nominations"], "canonical text produced no nomination at all"
    # Amendment 1: corrected inputs may score differently, and the meaningful
    # witness is that they DO — not the sign. On a one-document corpus the
    # existing scorer's IDF term is negative; that is unchanged behaviour, not
    # a policy change.
    empty = nominate_at_percept(
        percept_text="what happened during the reboot?",
        percept_trace_id="t-empty", cutoff="2100-01-01T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=AID, ts=T, text="")],
        enabled=True, sink_path=None, population_known=True)
    assert empty["nominations"][0]["score"] == 0.0, "empty input should score 0"
    assert r["nominations"][0]["score"] != 0.0, \
        "recognition still scoring against nothing"


# ------------------------------------------------------ R2 / controls 2, 3

def test_c2_2_empty_canonical_text_is_unresolved():
    c = _produced()
    row = _row(c)
    row["candidate"]["text"] = ""
    admitted, unresolved = _admit([row])
    assert admitted == []
    assert unresolved[0]["artifact_id"] == AID


def test_c2_3_populated_detail_can_never_substitute():
    """The exact substitution C2 exists to forbid."""
    c = _produced()
    row = _row(c, detail="a plausible-looking substitute")
    row["candidate"]["text"] = ""
    admitted, unresolved = _admit([row])
    assert admitted == []
    assert all("substitute" not in json.dumps(u) for u in unresolved)


def test_c2_3b_detail_is_never_read_on_the_admission_path():
    from core.cognition import nominated_snapshot as ns
    src = pathlib.Path(ns.__file__).read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "admit_candidates")
    assert '"detail"' not in ast.unparse(fn)


# ---------------------------------------------- R3 (Amendment 2) / control 4

def test_c2_4_missing_candidate_id_is_unresolved():
    c = _produced()
    row = _row(c)
    row["candidate_id"] = ""
    admitted, unresolved = _admit([row])
    assert admitted == []


def test_amendment2_one_byte_text_mutation_is_unresolved_not_scored():
    c = _produced()
    row = _row(c)
    row["candidate"]["text"] = TEXT[:-1] + "X"      # digest now stale
    admitted, unresolved = _admit([row])
    assert admitted == []
    assert "digest" in unresolved[0]["reason"].lower()


def test_amendment2_candidate_id_mutation_is_unresolved_not_scored():
    c = _produced()
    row = _row(c)
    row["candidate_id"] = "ic-999888777666"
    row["candidate"]["candidate_id"] = "ic-999888777666"
    admitted, unresolved = _admit([row])
    assert admitted == []


def test_amendment2_recognition_shares_delivery_contract_not_its_own():
    """One admission function; recognition does not learn the schema twice."""
    from core.cognition import nominated_snapshot as ns
    src = pathlib.Path(ns.__file__).read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "admit_candidates")
    assert "freeze_selected" in ast.unparse(fn), \
        "admission must go through the same canonical verifier delivery uses"
    # and recognition must not verify digests independently
    rsrc = (REPO / "core" / "learning" / "pre_planner_recognition.py").read_text()
    assert "content_digest" not in rsrc


# ------------------------------------------- R4 / Amendment 1 (control 10)

SCORER_SHA = "0c7f40d2f84d7548f4260194c58dfa2b078a4f2cf7ff3926916a870f14d345da"


def test_amendment1_scorer_implementation_is_unchanged():
    """Same inputs, same behaviour. Corrected inputs may score differently."""
    import inspect
    from core.learning import pre_planner_recognition as ppr
    src = inspect.getsource(ppr.nominate_at_percept)
    body = src[src.index("scored = []"):src.index('receipt["nominations"]')]
    assert hashlib.sha256(body.encode()).hexdigest() == SCORER_SHA


def test_amendment1_identical_inputs_give_identical_behaviour():
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    p = [PerceptCandidate(artifact_id=AID, ts=T, text=TEXT)]
    kw = dict(percept_text="reboot session write", percept_trace_id="t",
              cutoff="2100-01-01T00:00:00+00:00", enabled=True,
              sink_path=None, population_known=True)
    a = nominate_at_percept(candidates=p, **kw)
    b = nominate_at_percept(candidates=p, **kw)
    assert a["nominations"] == b["nominations"]


def test_amendment1_no_new_ranking_machinery():
    src = (REPO / "core" / "learning" / "pre_planner_recognition.py").read_text()
    for banned in ("rerank", "tie_break", "tiebreak", "boost", "weight_",
                   "threshold", "cadence", "preference"):
        assert banned not in src.lower(), banned


# ------------------------------------------------------- R5 / control 8, 11

def test_r5_input_witness_is_recorded_and_named_distinctly():
    """A content-only hash, explicitly NOT the canonical candidate digest."""
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    admitted, _ = _admit([_row(_produced())])
    snap, row = admitted[0]
    r = nominate_at_percept(
        percept_text="reboot", percept_trace_id="t",
        cutoff="2100-01-01T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=snap.artifact_id, ts=T,
                                     text=snap.text)],
        enabled=True, sink_path=None, population_known=True,
        canonical_rows=[_row(_produced())])
    w = r["input_witness"][0]
    assert w["artifact_id"] == AID
    assert w["recognition_input_sha256"] == hashlib.sha256(TEXT.encode()).hexdigest()
    # distinct name AND distinct value from the canonical digest
    assert "content_digest" not in w
    assert w["recognition_input_sha256"] != _produced().content_digest


def test_control_11_the_receipt_carries_no_candidate_text(tmp_path):
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    sink = tmp_path / "r.jsonl"
    nominate_at_percept(
        percept_text="reboot", percept_trace_id="t",
        cutoff="2100-01-01T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=AID, ts=T, text=TEXT)],
        enabled=True, sink_path=sink, population_known=True,
        canonical_rows=[_row(_produced())])
    assert TEXT not in sink.read_text()


# ------------------------------------------------------------- R6 / G4

@pytest.mark.parametrize("known,expected", [
    (True, "complete"), (False, "incomplete"), (None, "unknown")])
def test_r6_g4_coverage_semantics_unchanged(known, expected):
    from core.learning.pre_planner_recognition import nominate_at_percept
    r = nominate_at_percept(percept_text="x", percept_trace_id="t",
                            cutoff="2100-01-01T00:00:00+00:00", candidates=[],
                            enabled=True, sink_path=None, population_known=known)
    assert r["coverage"] == expected


# ------------------------------------------------------------------- R7

def test_r7_the_nominated_span_is_never_rewritten():
    admitted, _ = _admit([_row(_produced())])
    assert admitted[0][0].text == TEXT


# ------------------------------------------------------------ control 12

def test_control_12_all_21_delivery_receipts_and_9_candidates_unchanged():
    lines = (REPO / "logs" / "candidate_delivery.jsonl").read_bytes().splitlines(keepends=True)
    assert len(lines) >= 21
    assert hashlib.sha256(b"".join(lines[:17])).hexdigest() == (
        "371b85139abb56a8cf1bb5c2a6ddfc02c076dd8c5418a4c22c1286439b27288e")
    assert hashlib.sha256(b"".join(lines[:21])).hexdigest() == PREFIX21_SHA
    rows = [json.loads(l) for l in
            (REPO / "logs" / "interpretation_candidates.jsonl").read_text().splitlines()
            if l.strip()]
    receipts = [r for r in rows if r.get("record") != "formation_epoch"]
    assert len(receipts) >= 9
    assert receipts[8]["candidate_id"] == "ic-6f026a7b8581"


def test_gates_remain_off():
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_C1B_PRE_PLANNER_RECOGNITION=0" in cfg
    assert "MAEZ_CANDIDATE_DELIVERY_ENABLED=0" in cfg
    assert "MAEZ_PHASE2B_FORMATION_ENABLED=1" in cfg


PREFIX21_SHA = "9cff2db0820d57a8f4f7263a4f7c85e1f828829961a3d438fb62bc83f0dd526b"


def test_the_live_caller_uses_the_gate_and_never_reads_detail():
    src = (REPO / "daemon" / "inbound_core.py").read_text()
    tree = ast.parse(src)
    # the old mapping must be gone
    assert 'text=str(_r.get("detail") or "")' not in src
    assert "admit_candidates as _c1b_admit" in src
    assert "text=_snap.text" in src
    assert "unresolved=_c1b_unresolved" in src
