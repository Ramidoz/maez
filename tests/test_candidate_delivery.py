# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Candidate Delivery — gates D1-D13 of 8c40bb4 / 84e2f62.

    Can Maez remember what was true then without silently assuming it is
    true now?

Delivery changes WHAT ACCOMPANIES a selected candidate, never WHICH
candidate is selected. The substrate preserves the old situation; it does
not explain the old situation on Maez's behalf.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from core.cognition.candidate_delivery import (
    DeliveryRefused,
    build_context_envelope,
    build_delivered_candidate,
)

ROOT = Path(__file__).resolve().parents[1]
AID = "8716d12c-9ba2-4988-b526-140000e42773"
SHA = "a" * 64


def _ctx(**kw):
    args = dict(produced_at="2026-09-01T23:51:21+00:00", producer="Maez",
                co_present_ids=(("id-1", "b" * 64),), co_present_coverage="complete",
                temporal_context={"local_human": "Monday", "continuity_breaks": 0})
    args.update(kw)
    return build_context_envelope(**args)


def _cand(**kw):
    args = dict(artifact_id=AID, content_sha256=SHA, original_producer="Maez",
                provenance_source="introspection", trust_tier="lived",
                authoritative_root_ids=("root-1",), root_coverage="partial",
                has_revision_ancestry=False, revision_envelope=(),
                promotion_status="not_promoted", promotion_reasons=("dream_shape_filter",),
                occurrence_only=False, context_envelope=_ctx(),
                delivery_reason="recognizer:R-lex rank 1")
    args.update(kw)
    return build_delivered_candidate(**args)


# ---------------- D1 the R10 refusal ----------------

def test_d1_revision_ancestry_without_its_envelope_is_refused(self=None):
    with pytest.raises(DeliveryRefused):
        _cand(has_revision_ancestry=True, revision_envelope=())


def test_d1_revision_ancestry_with_its_envelope_is_delivered():
    c = _cand(has_revision_ancestry=True,
              revision_envelope=({"revision_id": "r1", "relation_to_target": "contradicts"},))
    assert len(c["revision_envelope"]) == 1


def test_d1_no_revision_ancestry_needs_no_envelope():
    assert _cand()["revision_envelope"] == []


# ---------------- D2 every field, absent renders unknown ----------------

def test_d2_every_envelope_field_is_present():
    c = _cand()
    for k in ("artifact_id", "content_sha256", "original_producer", "provenance_source",
              "trust_tier", "authoritative_root_ids", "root_coverage",
              "has_revision_ancestry", "revision_envelope", "promotion_status",
              "promotion_reasons", "occurrence_only", "original_context_envelope",
              "delivery_reason"):
        assert k in c, f"missing {k}"


def test_d2_a_missing_value_renders_unknown_not_a_plausible_default():
    c = _cand(provenance_source="", trust_tier="", root_coverage="")
    assert c["provenance_source"] == "unknown"
    assert c["trust_tier"] == "unknown"
    assert c["root_coverage"] == "unknown"


# ---------------- D3 full ids ----------------

@pytest.mark.parametrize("bad", ["8716d12c", "8716d12c…", "", "8716d12c..."])
def test_d3_abbreviated_or_elided_artifact_ids_are_refused(bad):
    with pytest.raises(DeliveryRefused):
        _cand(artifact_id=bad)


# ---------------- D4 occurrence marking ----------------

def test_d4_archived_occurrence_must_declare_itself_as_such():
    c = _cand(occurrence_only=True)
    assert c["occurrence_only"] is True
    assert c["is_independently_grounded_evidence"] is False


def test_d4_an_occurrence_candidate_may_never_claim_grounding():
    c = _cand(occurrence_only=True, trust_tier="lived")
    assert c["is_independently_grounded_evidence"] is False


# ---------------- D5 self-authored is never a root ----------------

def test_d5_a_self_authored_candidate_is_not_an_authoritative_root():
    c = _cand(original_producer="Maez", provenance_source="introspection")
    assert c["may_be_authoritative_root"] is False


def test_d5_an_owner_utterance_may_be_a_root():
    c = _cand(original_producer="owner", provenance_source="user_utterance")
    assert c["may_be_authoritative_root"] is True


# ---------------- D6 repetition confers nothing ----------------

def test_d6_duplicate_precedents_deliver_as_separate_derivative_items():
    from core.cognition.candidate_delivery import summarise_delivery

    items = [_cand(artifact_id=AID), _cand(artifact_id="2" * 36), _cand(artifact_id="3" * 36)]
    s = summarise_delivery(items)
    assert s["item_count"] == 3
    assert s["independent_support_count"] == 0, "repetition must never become support"


# ---------------- D7 still_current is immutable ----------------

def test_d7_still_current_is_always_unknown():
    assert _ctx()["still_current"] == "unknown"


def test_d7_still_current_cannot_be_overridden_by_a_caller():
    with pytest.raises(TypeError):
        build_context_envelope(produced_at="t", producer="p", co_present_ids=(),
                               co_present_coverage="unknown", temporal_context={},
                               still_current="yes")


def test_d7_no_code_path_assigns_still_current_anything_else():
    tree = ast.parse((ROOT / "core/cognition/candidate_delivery.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "still_current":
            assert isinstance(node.value, ast.Constant) and node.value.value == "unknown"
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "still_current":
                    assert isinstance(node.value, ast.Constant)
                    assert node.value.value == "unknown"


# ---------------- D13 referent is never inferred ----------------

def test_d13_referent_is_unresolved_without_a_structural_edge():
    assert _ctx()["referent"] == "unresolved"


def test_d13_a_structural_edge_supplies_the_referent():
    assert _ctx(structural_referent_id="cue-42")["referent"] == "cue-42"


def test_d13_no_code_path_derives_the_referent_from_text():
    src = (ROOT / "core/cognition/candidate_delivery.py").read_text()
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("resolve_referent", "infer", "guess", "similar", "nearest", "match_text"):
        assert not any(verb in n for n in names), f"{verb}-shaped function present"


# ---------------- D8/D9 no synthesis, no cognition ----------------

def test_d8_no_merged_or_corrected_text_is_composed():
    c = _cand(has_revision_ancestry=True,
              revision_envelope=({"revision_id": "r1", "relation_to_target": "contradicts"},
                                 {"revision_id": "r2", "relation_to_target": "qualifies"}))
    # Key-based, not substring: the legitimate value "unresolved" contains
    # "resolved", and a substring check would have failed on correct output.
    keys = set(c) | {k for r in c["revision_envelope"] for k in r}
    for banned in ("corrected_text", "current_truth", "winner", "resolved_truth",
                   "merged_text", "canonical_corrected_text"):
        assert banned not in keys


def test_d9_no_model_or_similarity_machinery_is_reachable():
    tree = ast.parse((ROOT / "core/cognition/candidate_delivery.py").read_text())
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
    for f in ("llm_client", "brain_gateway", "chromadb", "embedding", "focused_cognition",
              "brain_loop", "recall"):
        assert not any(f in m for m in imported), f"{f} reachable from delivery"


# ---------------- D12 selection is untouched ----------------

def test_d12_delivery_imports_no_ranking_or_selection_machinery():
    """This milestone changes what accompanies a candidate, never which one."""
    src = (ROOT / "core/cognition/candidate_delivery.py").read_text()
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("rank", "score", "select", "order", "sort_candidates", "promote"):
        assert not any(verb in n for n in names), f"{verb}-shaped function present"


# ---------------- D10 the frozen adversarial case ----------------

def test_d10_the_e7_e5_case_delivers_context_without_claiming_applicability():
    """E7 was never false; its reach was the problem.

    The envelope states the Windows-session context. It must not claim that
    context made E7 applicable, and must not assert E7 is current.
    """
    e7 = _cand(
        artifact_id="e7-" + "0" * 33, original_producer="Maez",
        provenance_source="introspection", trust_tier="lived",
        context_envelope=_ctx(produced_at="2026-09-01T23:51:21+00:00", producer="Maez",
                              co_present_ids=(("windows-session-turn", "c" * 64),)),
        delivery_reason="recognizer:R-lex rank 2")
    ctx = e7["original_context_envelope"]
    assert ctx["still_current"] == "unknown"
    assert ctx["referent"] == "unresolved"
    assert ctx["co_present_ids"] == [["windows-session-turn", "c" * 64]]
    assert e7["may_be_authoritative_root"] is False
    keys = set(e7) | set(ctx)
    for banned in ("applicable", "applies", "reason_applicable", "still_true",
                   "why", "explanation"):
        assert banned not in keys, f"the envelope explains rather than records: {banned}"
