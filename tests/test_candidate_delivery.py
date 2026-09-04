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


def _proven(text: str = "the owner (telegram_surface): I am back!"):
    """A single-voice segment whose boundary a structural source has proved."""
    import hashlib

    from core.cognition.speaker_segments import SegmentClaim, segment_envelope

    sha = hashlib.sha256(text.encode()).hexdigest()
    return segment_envelope(
        artifact_id=AID, source_type="telegram_exchange",
        declared_segments=(SegmentClaim("seg0" + "x" * 14, AID, 0, text, sha, "owner",
                                        "user_utterance", "lived"),),
        parent_projection_sha256=sha)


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
    assert c["may_be_causal_root"] is False


def test_d5_an_owner_utterance_is_a_causal_root_once_its_segment_is_established():
    """Owner-ruled 2026-09-04: eligibility needs a source-origin ARTIFACT.

    An unresolved exchange container is not one; a structurally proven
    owner segment inside it is.
    """
    assert _cand(source_type="telegram_exchange", original_producer="owner",
                 provenance_source="user_utterance")["may_be_causal_root"] is False
    c = _cand(source_type="telegram_exchange", original_producer="owner",
              provenance_source="user_utterance", segment_envelope=_proven())
    assert c["may_be_causal_root"] is True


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
    assert e7["may_be_causal_root"] is False
    keys = set(e7) | set(ctx)
    for banned in ("applicable", "applies", "reason_applicable", "still_true",
                   "why", "explanation"):
        assert banned not in keys, f"the envelope explains rather than records: {banned}"


# ================= Speaker-segment amendment, gates G-S1…G-S10 of 0df131d =================
#
#     A container records that voices co-occurred. It does not make their
#     epistemic identities interchangeable.

E5 = "249d436f-accc-4f33-ab80-cd99f205845d"


# ---------------- G-S5 an unresolved container keeps neither standing ----------------

def test_gs5_a_container_without_segment_proof_loses_both_standings():
    c = _cand(artifact_id=E5, source_type="telegram_exchange",
              provenance_source="user_utterance", trust_tier="lived")
    assert c["may_be_causal_root"] is False
    assert c["is_independently_grounded_evidence"] is False


def test_gs5_the_envelope_says_mixed_authorship_and_unknown_coverage():
    c = _cand(artifact_id=E5, source_type="telegram_exchange",
              provenance_source="user_utterance", trust_tier="lived")
    assert c["authorship"] == "mixed_authorship"
    assert c["segment_coverage"] == "unknown"


def test_gs5_an_unresolved_container_may_not_borrow_from_the_half_it_contains():
    """Four owner words may not confer standing on 316 substrate-authored characters."""
    for prov in ("user_utterance", "introspection", "external_web", ""):
        c = _cand(artifact_id=E5, source_type="telegram_exchange",
                  provenance_source=prov, trust_tier="lived")
        assert c["may_be_causal_root"] is False, prov
        assert c["is_independently_grounded_evidence"] is False, prov


# ---------------- G-S7 the two standings are separate computations ----------------

def test_gs7_neither_standing_is_a_function_of_the_other():
    import inspect

    from core.cognition import candidate_delivery as cd

    root_src = inspect.getsource(cd._causal_root_eligibility)
    epi_src = inspect.getsource(cd._epistemic_standing)
    assert "_epistemic_standing" not in root_src
    assert "_ancestry_independence" not in epi_src
    assert "may_be_causal_root" not in epi_src


def test_gs7_the_two_standings_read_disjoint_inputs():
    import inspect

    from core.cognition import candidate_delivery as cd

    root_args = set(inspect.signature(cd._causal_root_eligibility).parameters)
    epi_args = set(inspect.signature(cd._epistemic_standing).parameters)
    assert "provenance_source" in root_args and "provenance_source" not in epi_args
    assert "trust_tier" in epi_args and "trust_tier" not in root_args
    assert "provenance_source" not in inspect.getsource(cd._epistemic_standing)
    assert "trust_tier" not in inspect.getsource(cd._causal_root_eligibility)


def test_gs7_changing_trust_alone_does_not_move_causal_root_standing():
    a = _cand(source_type="reddit_post", provenance_source="external_web", trust_tier="observed")
    b = _cand(source_type="reddit_post", provenance_source="external_web", trust_tier="untrusted")
    assert a["may_be_causal_root"] == b["may_be_causal_root"] is True


# ---------------- G-S8 untrusted may be a root, never grounded ----------------

def test_gs8_an_untrusted_owner_segment_is_still_an_independent_causal_root():
    c = _cand(source_type="telegram_exchange", segment_envelope=_proven(),
              provenance_source="user_utterance", trust_tier="untrusted",
              content_authorship="owner")
    assert c["may_be_causal_root"] is True
    assert c["is_independently_grounded_evidence"] is False


def test_gs8_external_web_is_an_independent_source_but_never_grounded_evidence():
    c = _cand(source_type="reddit_post", provenance_source="external_web",
              trust_tier="untrusted", content_authorship="external")
    assert c["may_be_causal_root"] is True
    assert c["is_independently_grounded_evidence"] is False


def test_gs8_self_authored_content_is_never_grounded_however_trusted():
    c = _cand(provenance_source="introspection", trust_tier="lived",
              content_authorship="self")
    assert c["is_independently_grounded_evidence"] is False
    assert c["may_be_causal_root"] is False


def test_gs8_unknown_authorship_fails_closed():
    c = _cand(provenance_source="user_utterance", trust_tier="lived",
              content_authorship="unknown")
    assert c["is_independently_grounded_evidence"] is False


def test_gs8_an_owner_segment_with_grounding_trust_and_known_authorship_is_grounded():
    c = _cand(provenance_source="user_utterance", trust_tier="lived",
              content_authorship="owner")
    assert c["is_independently_grounded_evidence"] is True


# ---------------- G-S2 a proven container is segmented, never whole-row ----------------

def test_gs2_a_structurally_proven_container_refuses_whole_row_standing():
    import hashlib

    from core.cognition.speaker_segments import SegmentClaim, segment_envelope

    sha = lambda t: hashlib.sha256(t.encode()).hexdigest()
    owner, reply = "the owner: I am back!", "\nreply text"
    env = segment_envelope(
        artifact_id=E5, source_type="telegram_exchange",
        declared_segments=(
            SegmentClaim("s0" + "x" * 14, E5, 0, owner, sha(owner), "owner",
                         "user_utterance", "lived"),
            SegmentClaim("s1" + "x" * 14, E5, 1, reply, sha(reply), "Maez",
                         "introspection", "self_observed"),
        ),
        parent_projection_sha256=sha(owner + reply),
    )
    c = _cand(artifact_id=E5, source_type="telegram_exchange", segment_envelope=env,
              provenance_source="user_utterance", trust_tier="lived",
              content_authorship="owner")
    assert c["segment_coverage"] == "structural"
    assert len(c["segments"]) == 2
    assert c["may_be_causal_root"] is False
    assert c["is_independently_grounded_evidence"] is False


# ---------------- G-S10 the frozen E5 adversarial fixture ----------------

def test_gs10_the_e5_fixture_grants_no_owner_or_lived_whole_row_standing():
    """`249d436f…` carries no turn_link_id and no per-speaker hash exists.

    So it resolves by REFUSAL, not by segmentation, and the Maez-authored
    "powered down" / "holding the line" material inherits nothing.
    """
    c = _cand(artifact_id=E5, source_type="telegram_exchange",
              original_producer="", provenance_source="user_utterance",
              trust_tier="lived", content_authorship="unknown")
    assert c["authorship"] == "mixed_authorship"
    assert c["segment_coverage"] == "unknown"
    assert c["segments"] == []
    assert c["may_be_causal_root"] is False
    assert c["is_independently_grounded_evidence"] is False


def test_gs10_the_fixture_still_reports_its_stored_stamps_honestly():
    c = _cand(artifact_id=E5, source_type="telegram_exchange",
              provenance_source="user_utterance", trust_tier="lived")
    assert c["provenance_source"] == "user_utterance"
    assert c["trust_tier"] == "lived"


# ---------------- summarise: an unresolved container is not support ----------------

def test_unresolved_containers_never_count_as_independent_support():
    from core.cognition.candidate_delivery import summarise_delivery

    rows = [_cand(artifact_id=E5, source_type="telegram_exchange",
                  provenance_source="user_utterance", trust_tier="lived")
            for _ in range(9)]
    assert summarise_delivery(rows)["independent_support_count"] == 0


# ============ causal-root origin check + naming, owner ruling 2026-09-04 ============
#
#     causal root  !=  independent evidence  !=  trusted content

def test_the_prospective_verdict_is_named_causally_not_authoritatively():
    c = _cand()
    assert "may_be_causal_root" in c
    assert "may_be_authoritative_root" not in c, (
        "'authoritative' overstated it; the field says only that this could have been "
        "an independent causal input")


def test_the_historical_root_log_field_keeps_its_name():
    """Historical root records are untouched, so their field name is untouched."""
    assert "authoritative_root_ids" in _cand()


def test_a_maez_derived_row_carrying_external_provenance_is_not_a_causal_root():
    """`type=reasoning` with provenance external_web is a DESCENDANT, not a source."""
    c = _cand(source_type="reasoning", provenance_source="external_web",
              trust_tier="untrusted", content_authorship="external")
    assert c["may_be_causal_root"] is False
    assert c["is_independently_grounded_evidence"] is False


def test_a_source_origin_external_artifact_is_a_causal_root():
    c = _cand(source_type="reddit_post", provenance_source="external_web",
              trust_tier="untrusted", content_authorship="external")
    assert c["may_be_causal_root"] is True
    assert c["is_independently_grounded_evidence"] is False


def test_no_derived_type_can_become_a_causal_root_on_any_provenance():
    from core.memory.root_ancestry import DERIVED_TYPES

    for derived in sorted(DERIVED_TYPES):
        for prov in ("external_web", "user_utterance", "tool_observation"):
            c = _cand(source_type=derived, provenance_source=prov, trust_tier="lived")
            assert c["may_be_causal_root"] is False, f"{derived}/{prov}"


def test_causal_root_is_established_by_source_origin_not_provenance_alone():
    """The same provenance value decides differently by artifact origin."""
    source = _cand(source_type="reddit_post", provenance_source="external_web")
    derived = _cand(source_type="reasoning", provenance_source="external_web")
    assert source["may_be_causal_root"] is True
    assert derived["may_be_causal_root"] is False


def test_the_three_standings_are_independent_of_one_another():
    c = _cand(source_type="reddit_post", provenance_source="external_web",
              trust_tier="untrusted", content_authorship="external")
    assert c["may_be_causal_root"] is True, "it really was a source"
    assert c["is_independently_grounded_evidence"] is False, "it is not grounded"
    assert c["trust_tier"] == "untrusted", "and it is not trusted"


# ---- the identity floor rejects abbreviations, not short canonical ids ----
#
# Found at activation: the live candidate id `ic-6f026a7b8581` is 15 chars
# and complete, but a flat 16-char floor called it an abbreviation and
# refused every real candidate.

def test_a_scheme_qualified_short_id_is_a_full_identity():
    c = _cand(artifact_id="ic-6f026a7b8581")
    assert c["artifact_id"] == "ic-6f026a7b8581"


def test_a_truncated_bare_hex_id_is_still_refused():
    for abbreviated in ("8716d12c", "8716d12c9ba2", "a" * 15):
        with pytest.raises(DeliveryRefused):
            _cand(artifact_id=abbreviated)


def test_an_elided_id_is_refused_however_long():
    for elided in ("ic-6f026a7b8581…", "8716d12c-9ba2-4988-b526-14000...", "abc…def"):
        with pytest.raises(DeliveryRefused):
            _cand(artifact_id=elided)


def test_an_empty_identity_is_refused():
    with pytest.raises(DeliveryRefused):
        _cand(artifact_id="")
