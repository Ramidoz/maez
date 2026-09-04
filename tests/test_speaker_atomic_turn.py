# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Speaker-Atomic Turn Storage — gates T-G1…T-G13 of b3e33bd + d79f9e2.

    Do not activate a provenance-sensitive reader while still
    manufacturing ambiguous records.

The reader learned to refuse an unproved boundary. This is the writer: it
stops destroying the boundary at creation. Forward only — no historical
row is read, migrated or rewritten.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from core.memory.speaker_atomic_turn import (
    AUTHOR_MAEZ,
    AUTHOR_OWNER,
    AUTHOR_SUBSTRATE,
    MAEZ_AUTHORING_ORIGINS,
    author_of_delivery,
    build_turn_segments,
    record_turn_segments,
)

ROOT = Path(__file__).resolve().parents[1]
OWNER = "the owner (telegram_surface): I am back!"
REPLY = "\nMaez: Welcome back. It has been a calm stretch since you powered down."


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def _turn(turn_id="t-1" + "a" * 16, origin="model_output", **kw):
    args = dict(turn_id=turn_id, parent_container_id="row-" + "b" * 16,
                owner_segment_text=OWNER, reply_segment_text=REPLY,
                reply_delivered_origin=origin, recorded_at="2026-09-04T18:00:00+00:00")
    args.update(kw)
    return build_turn_segments(**args)


# ---------------- T-G1 exact bytes, separately, at creation ----------------

def test_tg1_a_turn_yields_one_segment_per_voice_with_exact_bytes():
    r = _turn()
    assert len(r["segments"]) == 2
    assert [s["content"] for s in r["segments"]] == [OWNER, REPLY]
    for s in r["segments"]:
        assert s["content_sha256"] == _sha(s["content"])
        assert s["content_chars"] == len(s["content"])


def test_tg1_the_ordered_projection_reproduces_the_parent_container():
    r = _turn()
    assert r["parent_projection_sha256"] == _sha(OWNER + REPLY)


# ---------------- T-G2 stable, distinct occurrence identity ----------------

def test_tg2_identical_text_in_two_turns_stays_two_occurrences():
    a = _turn(turn_id="turn-a" + "z" * 14)
    b = _turn(turn_id="turn-b" + "z" * 14)
    assert a["segments"][0]["content_sha256"] == b["segments"][0]["content_sha256"]
    assert (a["segments"][0]["occurrence_identity"]
            != b["segments"][0]["occurrence_identity"])


def test_tg2_occurrence_identity_is_stable_and_position_sensitive():
    assert (_turn()["segments"][0]["occurrence_identity"]
            == _turn()["segments"][0]["occurrence_identity"])
    r = _turn()
    assert (r["segments"][0]["occurrence_identity"]
            != r["segments"][1]["occurrence_identity"])


# ---------------- T-G3 structural parent turn identity ----------------

def test_tg3_every_segment_names_the_turn_it_belongs_to():
    r = _turn(turn_id="turn-xyz" + "q" * 12)
    assert r["turn_id"] == "turn-xyz" + "q" * 12
    for index, s in enumerate(r["segments"]):
        assert s["turn_id"] == r["turn_id"]
        assert s["position"] == index


# ---------------- T-G4 / T-G10 authorship is mechanically established ----------------

def test_tg4_owner_and_reply_carry_different_authorship():
    o, m = _turn()["segments"]
    assert (o["author"], o["provenance_source"]) == (AUTHOR_OWNER, "user_utterance")
    assert (m["author"], m["provenance_source"]) == (AUTHOR_MAEZ, "model_output")


def test_tg10_only_model_output_and_model_rewritten_establish_maez_authorship():
    assert MAEZ_AUTHORING_ORIGINS == frozenset({"model_output", "model_rewritten"})
    for origin in sorted(MAEZ_AUTHORING_ORIGINS):
        assert author_of_delivery(origin) == AUTHOR_MAEZ


def test_tg10_a_substrate_delivery_keeps_its_own_authorship():
    """A fallback that reached the owner under Maez's name was not Maez's."""
    for origin in ("substrate_error_fallback", "substrate_canned_reply",
                   "substrate_guard_replacement", "substrate_role_violation", "unknown"):
        seg = _turn(origin=origin)["segments"][1]
        assert seg["author"] == AUTHOR_SUBSTRATE, origin
        assert seg["provenance_source"] == origin, "the actual origin is preserved"


def test_tg10_the_authoring_origins_match_the_canonical_module():
    from core.cognition.delivered_origin import (
        ORIGIN_MODEL_OUTPUT,
        ORIGIN_MODEL_REWRITTEN,
    )

    assert MAEZ_AUTHORING_ORIGINS == frozenset({ORIGIN_MODEL_OUTPUT, ORIGIN_MODEL_REWRITTEN})


# ---------------- T-G11 / T-G13 external material is basis, not authorship ----------------

def test_tg11_an_ordinary_reply_is_never_stamped_self_web_claim():
    for origin in ("model_output", "model_rewritten", "substrate_canned_reply"):
        assert _turn(origin=origin)["segments"][1]["provenance_source"] != "self_web_claim"
    assert "self_web_claim" not in (ROOT / "core/memory/speaker_atomic_turn.py").read_text()


def test_tg13_external_material_travels_as_basis_of_the_maez_segment():
    r = _turn(external_basis={"basis_ids": ["web-1", "web-2"], "basis_coverage": "partial"})
    owner, maez = r["segments"]
    assert maez["provenance_source"] == "model_output", "authorship is unchanged by basis"
    assert maez["external_basis"]["basis_ids"] == ["web-1", "web-2"]
    assert owner["external_basis"]["basis_ids"] == []


def test_tg13_unstated_basis_is_unknown_never_invented():
    maez = _turn()["segments"][1]
    assert maez["external_basis"] == {"basis_ids": [], "basis_coverage": "unknown"}


# ---------------- T-G7 the reader can verify what the writer recorded ----------------

def test_tg7_stored_segments_verify_as_structural_coverage():
    from core.cognition.speaker_segments import SegmentClaim, segment_envelope

    r = _turn()
    claims = tuple(
        SegmentClaim(segment_id=s["occurrence_identity"], parent_occurrence_id=r["turn_id"],
                     position=s["position"], text=s["content"],
                     content_sha256=s["content_sha256"], producer=s["author"],
                     provenance_source=s["provenance_source"], trust_tier="")
        for s in r["segments"]
    )
    env = segment_envelope(artifact_id=r["parent_container_id"],
                           source_type="telegram_exchange", declared_segments=claims,
                           parent_projection_sha256=r["parent_projection_sha256"])
    assert env["segment_coverage"] == "structural"
    assert len(env["segments"]) == 2
    assert env["whole_row_standing_permitted"] is False


# ---------------- T-G6 no boundary is discovered from text ----------------

def test_tg6_no_boundary_is_ever_derived_from_text():
    src = (ROOT / "core/memory/speaker_atomic_turn.py").read_text()
    for banned in (".split(", ".partition(", ".rpartition(", ".find(", ".index(",
                   ".startswith(", ".endswith(", "import re", "re.compile",
                   "re.search", "re.match", "difflib", "SequenceMatcher",
                   "Maez:", "the owner ("):
        assert banned not in src, f"a writer must not use {banned!r} to find a boundary"


# ---------------- no new epistemic judgment is introduced ----------------

def test_no_epistemic_standing_judgment_is_recorded():
    """This records WHO produced the bytes, never whether the claim is true."""
    r = _turn()
    keys = set(r) | {k for s in r["segments"] for k in s}
    for banned in ("trust_tier", "grounded", "is_independently_grounded_evidence",
                   "may_be_causal_root", "importance", "salience", "confidence",
                   "verdict", "true"):
        assert banned not in keys, banned


# ---------------- persistence ----------------

def test_the_record_is_appended_and_carries_no_persistence_state(tmp_path):
    sink = tmp_path / "speaker_atomic_turns.jsonl"
    a = record_turn_segments(_turn(turn_id="t-a" + "c" * 16), sink_path=sink)
    b = record_turn_segments(_turn(turn_id="t-b" + "c" * 16), sink_path=sink)
    assert a["persisted"] is True and b["persisted"] is True
    lines = sink.read_text().splitlines()
    assert len(lines) == 2
    for line in lines:
        row = json.loads(line)
        assert "persisted" not in row and "receipt_written" not in row
        assert row["schema_version"] == "speaker_atomic_turn.v1"


def test_no_sink_means_no_write_and_no_crash():
    assert record_turn_segments(_turn(), sink_path=None)["persisted"] is False


def test_the_writer_never_reads_or_migrates_history():
    src = (ROOT / "core/memory/speaker_atomic_turn.py").read_text()
    tree = ast.parse(src)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
    for banned in ("chromadb", "sqlite3", "memory_manager", "backfill", "migrate"):
        assert not any(banned in m for m in imported), banned


# ---------------- the wire: composition must reconstruct the container ----------------

def test_the_composed_segments_reconstruct_decide_turn_storage_output():
    """The guard that makes the wire self-verifying instead of hopeful.

    The daemon composes the two segment texts from the SAME variables the
    combined record is built from, then refuses to record unless their
    ordered concatenation is byte-equal to it. Format drift then yields
    nothing written, never a false projection.
    """
    from daemon.maez_daemon import decide_turn_storage

    specs = decide_turn_storage(source="telegram_surface", text="I am back!",
                                reply="Welcome back.", web_grounded=False,
                                hygiene_enabled=False)
    assert len(specs) == 1, "the ordinary path writes one combined container"
    owner_seg = "the owner (telegram_surface): I am back!"
    reply_seg = "\nMaez: Welcome back."
    assert owner_seg + reply_seg == specs[0].content


def test_the_web_grounded_branch_is_already_atomic_and_is_left_alone():
    from daemon.maez_daemon import decide_turn_storage

    specs = decide_turn_storage(source="telegram_surface", text="q", reply="a",
                                web_grounded=True, hygiene_enabled=True)
    assert len(specs) == 2, "already speaker-separated; there is no container to prove"
