# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C1 — one canonical digest definition, producer to delivery.

    A fixture authored to the checker's expectation cannot falsify the checker.

Every candidate here is built by CALLING THE REAL PRODUCER. No digest is
hand-authored anywhere in this file; that is the defect these controls exist to
prevent recurring.
"""
import ast
import hashlib
import json
import pathlib

import pytest

from core.learning.interpretation_candidate import intake

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = "the reboot mattered because the session was mid-write"
AID = "ic-6f026a7b8581"
T = "2099-01-01T00:00:00+00:00"


def _produced(text=TEXT, aid=AID):
    """A candidate from the real producer. Its digest is whatever it says."""
    return intake(candidate_id=aid, text=text, derived_at=T, nominated_at=T,
                  candidate_created_at=T, source_finalized_at=T,
                  mechanism="posthoc_extractive_self_nomination",
                  derived_in_trace_id="t-1", evidence_surface="telegram_surface")


def _row(c):
    """The store row shape the real serializer writes."""
    return {"candidate_id": c.candidate_id, "nominated_at": c.nominated_at,
            "nominator_identity": "qwen36-35b-sft",
            "source_type": "telegram_exchange",
            "provenance_source": "user_utterance", "trust_tier": "lived",
            "source_artifact_id": "t-1", "detail": "",
            "candidate": {"candidate_id": c.candidate_id, "text": c.text,
                          "content_digest": c.content_digest,
                          "derived_at": c.derived_at,
                          "source_finalized_at": c.ancestry.source_finalized_at}}


# ------------------------------------------------------------ C1.1 / C1.4

def test_c1_1_a_real_producer_row_passes_unmodified():
    from core.cognition.nominated_snapshot import freeze_selected
    c = _produced()
    snap = freeze_selected(artifact_id=c.candidate_id, canonical_row=_row(c))
    assert snap.text == TEXT
    assert snap.content_digest == c.content_digest


def test_c1_4_no_candidate_digest_is_hand_authored_in_these_controls():
    """The candidate FIXTURES must call the producer, never restate its
    convention.

    Scoped to the fixture builders. A file-wide ban also caught the receipts
    integrity check, which hashes an evidence FILE rather than authoring a
    candidate digest — the same over-broad-guard mistake this suite exists to
    stop repeating.
    """
    src = pathlib.Path(__file__).read_text()
    tree = ast.parse(src)
    builders = [n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name in {"_produced", "_row"}]
    assert len(builders) == 2
    for fn in builders:
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                assert name not in {"sha256", "_digest", "canonical_digest"}, \
                    "a fixture hand-authored a digest instead of calling the producer"


# ------------------------------------------------------------------ C1.2

def test_c1_2_a_one_byte_text_mutation_fails():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    c = _produced()
    row = _row(c)
    row["candidate"]["text"] = TEXT[:-1] + "X"      # one byte
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id=c.candidate_id, canonical_row=row)


# ------------------------------------------------------------------ C1.3

def test_c1_3_a_candidate_id_mutation_fails():
    """The id participates in the canonical contract, so it must be bound."""
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    c = _produced()
    row = _row(c)
    row["candidate_id"] = "ic-999888777666"
    row["candidate"]["candidate_id"] = "ic-999888777666"
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id="ic-999888777666", canonical_row=row)


def test_c1_3b_reattaching_text_to_another_identity_fails():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    other = _produced(aid="ic-999888777666")
    row = _row(other)
    row["candidate"]["content_digest"] = _produced().content_digest   # wrong id's digest
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id=other.candidate_id, canonical_row=row)


# ------------------------------------------------------- P1 / P2 structure

def test_p1_the_verification_path_defines_no_digest_of_its_own():
    """Scoped to CANDIDATE VERIFICATION.

    A module-wide ban also caught `recognition_input_sha256`, which is a
    deliberately separate content-only witness required by C2 R5 and named so it
    cannot be mistaken for the canonical digest. Banning it would have forced
    the two questions back into one name, which is the ambiguity C1 was.
    """
    src = (REPO / "core" / "cognition" / "nominated_snapshot.py").read_text()
    tree = ast.parse(src)
    verifiers = {"_content_digest", "freeze_selected", "verify_integrity"}
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name in verifiers:
            for node in ast.walk(fn):
                name = (getattr(node.func, "attr", None) or
                        getattr(node.func, "id", None)) if isinstance(node, ast.Call) else None
                assert name != "sha256", f"{fn.name} computes its own digest"


def test_p2_one_definition_governs_the_whole_path():
    from core.cognition import nominated_snapshot as ns
    from core.learning import interpretation_candidate as ic
    assert ns.canonical_digest is ic._digest or \
        ns.canonical_digest.__module__ == ic.__name__


def test_p3_the_producer_is_unchanged():
    src = (REPO / "core" / "learning" / "interpretation_candidate.py").read_text()
    assert '_digest({"candidate_id": self.candidate_id, "text": self.text})' in src


# --------------------------------------------------------- C1.5 / C1.6

def test_c1_5_the_historical_candidate_verifies_and_is_not_rewritten():
    from core.cognition.nominated_snapshot import freeze_selected
    rows = [json.loads(l) for l in
            (REPO / "logs" / "interpretation_candidates.jsonl").read_text().splitlines()]
    live = [r for r in rows if r.get("candidate_id") == AID][0]
    assert live["candidate"]["content_digest"] == (
        "479a2be17d21a19388ff4b0458daf893dbb685e24402fb5f0617992d85c39f32")
    row = dict(live)
    row.setdefault("source_type", "telegram_exchange")
    row.setdefault("provenance_source", "user_utterance")
    row.setdefault("trust_tier", "lived")
    snap = freeze_selected(artifact_id=AID, canonical_row=row)
    assert snap.text == live["candidate"]["text"]


def test_c1_6_the_seventeen_historical_receipts_are_byte_identical():
    """Asserted as an unchanged PREFIX, not as the whole file.

    Delivery was live between reactivation and this freeze, so four natural
    rows followed the historical seventeen. The standing claim attaches to the
    first seventeen, which are append-only and must never move.
    """
    p = REPO / "logs" / "candidate_delivery.jsonl"
    lines = p.read_bytes().splitlines(keepends=True)
    assert len(lines) >= 17
    prefix = b"".join(lines[:17])
    assert hashlib.sha256(prefix).hexdigest() == (
        "371b85139abb56a8cf1bb5c2a6ddfc02c076dd8c5418a4c22c1286439b27288e")


def test_gates_remain_off_for_recognition_and_delivery():
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_C1B_PRE_PLANNER_RECOGNITION=0" in cfg
    assert "MAEZ_CANDIDATE_DELIVERY_ENABLED=0" in cfg
    assert "MAEZ_PHASE2B_FORMATION_ENABLED=1" in cfg
