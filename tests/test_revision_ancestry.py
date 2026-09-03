# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Append-only revision ancestry — gates R1-R9 of 95b5d35.

    Revision changes the standing of history; it does not change history.

R10 (C1 inheritance) is a future blocking invariant and is deliberately NOT
implemented or tested here.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from core.memory.revision_ancestry import (
    RELATION_TO_TARGET,
    REVISION_ORIGIN,
    RevisionEvent,
    RevisionRejected,
    build,
    read_all,
    record,
    revision_envelope,
)

ROOT = Path(__file__).resolve().parents[1]
TARGET = "8716d12c-9ba2-4988-b526-140000e42773"
OTHER = "2992597f-819b-47df-9c34-084b60397606"
H1 = "a" * 64
H2 = "b" * 64


def _store(**extra):
    base = {TARGET: "the historical claim", OTHER: "the basis utterance"}
    base.update(extra)
    return lambda aid: base.get(aid)


def _build(**kw):
    args = dict(
        target_artifact_id=TARGET,
        target_content_hash=H1,
        relation_to_target="contradicts",
        revision_origin="owner_correction",
        basis_artifact_ids=(OTHER,),
        basis_content_hashes=(H2,),
        actor="owner:telegram",
        created_at="2026-09-03T18:00:00-05:00",
        resolver=_store(),
    )
    args.update(kw)
    return build(**args)


# ---------------- R1 target immutability ----------------

def test_r1_appending_a_revision_leaves_the_target_byte_identical(tmp_path):
    sink = tmp_path / "rev.jsonl"
    store = {TARGET: "the historical claim"}
    before = store[TARGET]
    record(_build(resolver=lambda a: store.get(a)), sink_path=sink)
    assert store[TARGET] == before
    assert store[TARGET] == "the historical claim"


# ---------------- R2 causal identity ----------------

@pytest.mark.parametrize("bad", ["8716d12c", "8716d12c…", "8716d12c...", ""])
def test_r2_truncated_or_elided_target_id_is_rejected(bad):
    with pytest.raises(RevisionRejected):
        _build(target_artifact_id=bad)


def test_r2_truncated_basis_id_is_rejected():
    with pytest.raises(RevisionRejected):
        _build(basis_artifact_ids=("2992597f…",))


def test_r2_short_hash_is_rejected():
    with pytest.raises(RevisionRejected):
        _build(target_content_hash="a" * 16)


# ---------------- R3 plurality ----------------

def test_r3_a_second_revision_leaves_the_first_byte_identical(tmp_path):
    sink = tmp_path / "rev.jsonl"
    record(_build(), sink_path=sink)
    first = sink.read_text()
    record(_build(relation_to_target="qualifies"), sink_path=sink)
    assert sink.read_text().startswith(first)
    assert len(read_all(sink_path=sink)) == 2


# ---------------- R4 disagreement survives ----------------

def test_r4_two_incompatible_revisions_on_one_target_coexist(tmp_path):
    sink = tmp_path / "rev.jsonl"
    record(_build(relation_to_target="contradicts"), sink_path=sink)
    record(_build(relation_to_target="qualifies"), sink_path=sink)
    env = revision_envelope(TARGET, sink_path=sink, resolver=_store())
    rels = [r["relation_to_target"] for r in env["revisions"]]
    assert rels == ["contradicts", "qualifies"]


def test_r4_no_resolution_field_exists_anywhere():
    d = _build().to_dict()
    banned = {"truth", "invalid", "current_truth", "latest_revision_wins",
              "canonical_corrected_text", "winner", "resolved_truth", "supersedes_all"}
    assert banned.isdisjoint(d.keys())


# ---------------- R5 basis ancestry ----------------

def test_r5_a_missing_basis_renders_unresolved_and_is_never_guessed():
    ev = _build(basis_artifact_ids=("11111111-2222-3333-4444-555555555555",))
    assert ev.basis_resolved == (False,)
    assert ev.to_dict()["basis_resolved"] == [False]


def test_r5_basis_arrays_must_be_parallel():
    with pytest.raises(RevisionRejected):
        _build(basis_artifact_ids=(OTHER, OTHER), basis_content_hashes=(H2,))


# ---------------- R6 axis independence ----------------

def test_r6_same_relation_different_origin():
    a = _build(relation_to_target="contradicts", revision_origin="owner_correction")
    b = _build(relation_to_target="contradicts", revision_origin="sensor_evidence")
    assert a.relation_to_target == b.relation_to_target
    assert a.revision_origin != b.revision_origin
    assert a.revision_id != b.revision_id


def test_r6_same_origin_different_relation():
    a = _build(relation_to_target="contradicts", revision_origin="owner_correction")
    b = _build(relation_to_target="narrows", revision_origin="owner_correction")
    assert a.revision_origin == b.revision_origin
    assert a.relation_to_target != b.relation_to_target


def test_r6_no_code_path_derives_one_axis_from_the_other():
    """AST, not substring — a docstring naming both fields must not trip this."""
    tree = ast.parse((ROOT / "core/memory/revision_ancestry.py").read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = " ".join(ast.dump(t) for t in node.targets)
        value = ast.dump(node.value)
        if "relation_to_target" in targets:
            assert "revision_origin" not in value, "relation derived from origin"
        if "revision_origin" in targets:
            assert "relation_to_target" not in value, "origin derived from relation"


def test_r6_both_axes_are_actor_selected_from_closed_enums():
    with pytest.raises(RevisionRejected):
        _build(relation_to_target="probably_wrong")
    with pytest.raises(RevisionRejected):
        _build(revision_origin="vibes")
    assert "contradicts" in RELATION_TO_TARGET and "other" in RELATION_TO_TARGET
    assert "owner_correction" in REVISION_ORIGIN and "other" in REVISION_ORIGIN


# ---------------- R7 non-resolving aperture ----------------

def test_r7_the_envelope_exposes_exactly_four_keys_and_composes_nothing(tmp_path):
    sink = tmp_path / "rev.jsonl"
    record(_build(), sink_path=sink)
    env = revision_envelope(TARGET, sink_path=sink, resolver=_store())
    assert set(env) == {"artifact", "revisions", "bases", "coverage"}
    assert env["artifact"] == "the historical claim"
    assert env["coverage"] in {"complete", "partial"}


def test_r7_an_artifact_with_no_revisions_returns_an_empty_list(tmp_path):
    sink = tmp_path / "rev.jsonl"
    sink.write_text("")
    env = revision_envelope(TARGET, sink_path=sink, resolver=_store())
    assert env["revisions"] == []


def test_r7_unresolvable_bases_make_coverage_partial(tmp_path):
    sink = tmp_path / "rev.jsonl"
    record(_build(basis_artifact_ids=("11111111-2222-3333-4444-555555555555",)),
           sink_path=sink)
    env = revision_envelope(TARGET, sink_path=sink, resolver=_store())
    assert env["coverage"] == "partial"


# ---------------- R8 no cognition ----------------

def test_r8_no_cognition_is_reachable_from_this_module():
    src = (ROOT / "core/memory/revision_ancestry.py").read_text()
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = ("llm_client", "brain_gateway", "memory_manager", "chromadb",
                 "focused_cognition", "brain_loop", "salience")
    for f in forbidden:
        assert not any(f in m for m in imported), f"{f} reachable from revision ancestry"
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for verb in ("rank", "score", "promote", "adopt", "believe", "resolve_truth"):
        assert not any(verb in n for n in names), f"{verb}-shaped function present"


# ---------------- R9 missing identity fails honestly ----------------

def test_r9_an_unknown_target_is_recorded_unresolved_not_silently_authoritative():
    ev = _build(target_artifact_id="99999999-8888-7777-6666-555555555555")
    assert ev.target_resolved is False
    assert ev.to_dict()["target_resolved"] is False


def test_r9_a_resolved_target_says_so():
    assert _build().target_resolved is True


# ---------------- schema / sink discipline ----------------

def test_revision_id_is_deterministic_over_the_event_body():
    assert _build().revision_id == _build().revision_id
    assert _build().revision_id != _build(note="different").revision_id


def test_sink_is_append_only_one_json_object_per_line(tmp_path):
    sink = tmp_path / "rev.jsonl"
    record(_build(), sink_path=sink)
    record(_build(relation_to_target="retracted"), sink_path=sink)
    lines = [l for l in sink.read_text().splitlines() if l.strip()]
    assert len(lines) == 2
    for l in lines:
        assert isinstance(json.loads(l), dict)


def test_a_revision_event_may_itself_be_targeted_by_a_later_revision(tmp_path):
    sink = tmp_path / "rev.jsonl"
    first = _build()
    record(first, sink_path=sink)
    second = _build(target_artifact_id=first.revision_id,
                    resolver=_store(**{first.revision_id: "the earlier revision"}))
    record(second, sink_path=sink)
    assert second.target_resolved is True
    env = revision_envelope(first.revision_id, sink_path=sink,
                            resolver=_store(**{first.revision_id: "the earlier revision"}))
    assert len(env["revisions"]) == 1
