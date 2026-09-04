# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Speaker-segment provenance — gates G-S1…G-S6, G-S11 of 0df131d.

    A container records that voices co-occurred. It does not make their
    epistemic identities interchangeable.

A `telegram_exchange` row is a coalesced owner+Maez pair. Historical rows
discarded the boundary at write time, so it cannot be recovered. It is
never guessed.
"""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

from core.cognition.speaker_segments import (
    AUTHORSHIP_MIXED,
    AUTHORSHIP_SINGLE,
    COVERAGE_STRUCTURAL,
    COVERAGE_UNKNOWN,
    SegmentClaim,
    segment_envelope,
)

ROOT = Path(__file__).resolve().parents[1]
PARENT = "249d436f-accc-4f33-ab80-cd99f205845d"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _claim(text, position, **kw):
    args = dict(segment_id=f"seg-{position}-{'x' * 16}", parent_occurrence_id=PARENT,
                position=position, text=text, content_sha256=_sha(text),
                producer="owner", provenance_source="user_utterance", trust_tier="lived")
    args.update(kw)
    return SegmentClaim(**args)


# ---------------- G-S1 a container never gets one whole-row verdict ----------------

def test_gs1_a_container_without_proof_is_mixed_authorship_unknown():
    env = segment_envelope(artifact_id=PARENT, source_type="telegram_exchange")
    assert env["authorship"] == AUTHORSHIP_MIXED
    assert env["segment_coverage"] == COVERAGE_UNKNOWN
    assert env["segments"] == []


def test_gs1_an_unresolved_container_carries_no_whole_row_standing():
    env = segment_envelope(artifact_id=PARENT, source_type="telegram_exchange")
    assert env["whole_row_standing_permitted"] is False


def test_gs1_a_non_container_row_is_single_author_by_structure():
    env = segment_envelope(artifact_id=PARENT, source_type="reasoning")
    assert env["authorship"] == AUTHORSHIP_SINGLE
    assert env["segment_coverage"] == COVERAGE_STRUCTURAL
    assert env["whole_row_standing_permitted"] is True


# ---------------- G-S2 a proven mixed row yields >= 2 standing records ----------------

def test_gs2_a_proven_container_yields_one_record_per_voice():
    owner, reply = "the owner (telegram_surface): I am back!", "\nMaez: holding the line"
    env = segment_envelope(
        artifact_id=PARENT, source_type="telegram_exchange",
        declared_segments=(
            _claim(owner, 0),
            _claim(reply, 1, producer="Maez", provenance_source="introspection",
                   trust_tier="self_observed"),
        ),
        parent_projection_sha256=_sha(owner + reply),
    )
    assert env["segment_coverage"] == COVERAGE_STRUCTURAL
    assert len(env["segments"]) == 2
    assert [s["provenance_source"] for s in env["segments"]] == [
        "user_utterance", "introspection"]
    assert env["whole_row_standing_permitted"] is False, (
        "a proven mixed row is segmented, never given one whole-row verdict")


# ---------------- G-S4 boundaries come only from structural proof ----------------

def test_gs4_a_projection_that_does_not_reproduce_the_parent_is_refused():
    env = segment_envelope(
        artifact_id=PARENT, source_type="telegram_exchange",
        declared_segments=(_claim("owner half", 0), _claim("maez half", 1)),
        parent_projection_sha256=_sha("something else entirely"),
    )
    assert env["segment_coverage"] == COVERAGE_UNKNOWN
    assert env["segments"] == []
    assert "projection" in env["unresolved_reason"]


def test_gs4_a_segment_whose_bytes_do_not_match_its_hash_is_refused():
    bad = _claim("owner half", 0, content_sha256=_sha("different"))
    env = segment_envelope(
        artifact_id=PARENT, source_type="telegram_exchange",
        declared_segments=(bad,), parent_projection_sha256=_sha("owner half"),
    )
    assert env["segment_coverage"] == COVERAGE_UNKNOWN
    assert "content_sha256" in env["unresolved_reason"]


def test_gs4_no_declared_parent_projection_means_unresolved():
    env = segment_envelope(
        artifact_id=PARENT, source_type="telegram_exchange",
        declared_segments=(_claim("owner half", 0),), parent_projection_sha256="",
    )
    assert env["segment_coverage"] == COVERAGE_UNKNOWN


def test_gs4_the_organ_cannot_parse_text():
    src = (ROOT / "core/cognition/speaker_segments.py").read_text()
    for banned in (".split(", ".partition(", ".find(", ".index(", ".startswith(",
                   ".endswith(", "import re", "re.compile", "re.search", "re.match",
                   "difflib", "SequenceMatcher"):
        assert banned not in src, f"speaker segmentation must not use {banned!r}"
    tree = ast.parse(src)
    imports = sorted({n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
                     | {a.name for n in ast.walk(tree)
                        if isinstance(n, ast.Import) for a in n.names})
    assert imports == ["__future__", "dataclasses", "hashlib"], imports


# ---------------- G-S6 occurrence identity ----------------

def test_gs6_identical_text_in_two_exchanges_stays_two_occurrences():
    text = "the owner (telegram_surface): I am back!"
    a = segment_envelope(artifact_id="parent-a" + "x" * 12, source_type="telegram_exchange",
                         declared_segments=(_claim(text, 0, parent_occurrence_id="parent-a" + "x" * 12),),
                         parent_projection_sha256=_sha(text))
    b = segment_envelope(artifact_id="parent-b" + "x" * 12, source_type="telegram_exchange",
                         declared_segments=(_claim(text, 0, parent_occurrence_id="parent-b" + "x" * 12),),
                         parent_projection_sha256=_sha(text))
    ida, idb = a["segments"][0]["occurrence_identity"], b["segments"][0]["occurrence_identity"]
    assert ida != idb, "same bytes in different exchanges are different occurrences"
    assert a["segments"][0]["content_sha256"] == b["segments"][0]["content_sha256"]


def test_gs6_occurrence_identity_is_stable_across_runs():
    text = "the owner (telegram_surface): I am back!"
    mk = lambda: segment_envelope(
        artifact_id=PARENT, source_type="telegram_exchange",
        declared_segments=(_claim(text, 0),), parent_projection_sha256=_sha(text))
    assert mk()["segments"][0]["occurrence_identity"] == mk()["segments"][0]["occurrence_identity"]


def test_gs6_occurrence_identity_folds_parent_position_and_content():
    text = "abc"
    one = segment_envelope(artifact_id=PARENT, source_type="telegram_exchange",
                           declared_segments=(_claim(text, 0),),
                           parent_projection_sha256=_sha(text))["segments"][0]
    two = segment_envelope(artifact_id=PARENT, source_type="telegram_exchange",
                           declared_segments=(_claim("", 0), _claim(text, 1)),
                           parent_projection_sha256=_sha(text))["segments"][1]
    assert one["occurrence_identity"] != two["occurrence_identity"], "position must matter"


# ---------------- G-S11 nothing historical is rewritten ----------------

def test_gs11_the_organ_never_writes():
    src = (ROOT / "core/cognition/speaker_segments.py").read_text()
    for banned in ("open(", ".write(", "sqlite3", "Path(", "connect(", "os."):
        assert banned not in src, f"a projection organ must not use {banned!r}"


def test_gs11_the_envelope_is_a_projection_not_a_record():
    env = segment_envelope(artifact_id=PARENT, source_type="telegram_exchange")
    assert env["artifact_id"] == PARENT
    assert env["is_projection"] is True
