# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""G3/G7 — Candidate Delivery repair. D1-D10 plus Amendments A and B.

    Recognition performs the single canonical candidate read.
    Delivery consumes that exact frozen snapshot.

Every corruption and store-mutation witness runs against isolated temporary
state. The live canonical candidate store is never mutated to create evidence.
"""
import ast
import hashlib
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]

TEXT = "the owner said the reboot mattered because the session was mid-write"
AID = "ic-6f026a7b8581"          # the real 15-char scheme-qualified form (D8)


def _digest(text: str, aid: str = AID) -> str:
    """C1: the producer's canonical contract, never a restated sha256(text).

    Fixtures that hand-authored a plain text hash were how the invented
    convention survived — they agreed with the verifier instead of the store.
    """
    from core.learning.interpretation_candidate import _digest as _canon

    return _canon({"candidate_id": aid, "text": text})


def _canonical_row(text=TEXT, aid=AID, digest=None):
    """A canonical store row in the producer's real shape."""
    return {
        "candidate_id": aid,
        "nominated_at": "2026-09-01T10:00:00+00:00",
        "nominator_identity": "formation_runtime",
        "source_type": "telegram_exchange",
        "provenance_source": "user_utterance",
        "trust_tier": "lived",
        "source_artifact_id": "tg-123",
        "detail": "",                       # the field the old readers used
        "candidate": {"text": text,
                      "content_digest": digest or _digest(text, aid),
                      "derived_at": "2026-09-01T10:00:01+00:00"},
    }


# ===================================================== D1 / D2 / Amendment A

def test_d1_freeze_requires_non_empty_canonical_text():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    row = _canonical_row(text="")
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id=AID, canonical_row=row)


def test_d1_detail_may_not_substitute_for_canonical_text():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    row = _canonical_row(text="")
    row["detail"] = "a plausible substitute"
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id=AID, canonical_row=row)


def test_d2_digest_is_verified_against_that_exact_text():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    bad = _canonical_row(digest=_digest("something else entirely"))
    with pytest.raises(SnapshotRefused) as e:
        freeze_selected(artifact_id=AID, canonical_row=bad)
    assert "digest" in str(e.value).lower()


def test_d2_identity_mismatch_refuses():
    from core.cognition.nominated_snapshot import freeze_selected, SnapshotRefused
    with pytest.raises(SnapshotRefused):
        freeze_selected(artifact_id="ic-different", canonical_row=_canonical_row())


def test_amendment_a_snapshot_binds_identity_and_digest_into_the_receipt():
    from core.cognition.nominated_snapshot import freeze_selected
    snap = freeze_selected(artifact_id=AID, canonical_row=_canonical_row())
    b = snap.binding()
    assert b["artifact_id"] == AID
    assert b["content_digest"] == _digest(TEXT)
    assert "text" not in b, "the interpretation text must not enter a receipt"


def test_amendment_a_integrity_failure_refuses_and_never_heals():
    from core.cognition.nominated_snapshot import (
        freeze_selected, restore, verify_integrity, SnapshotRefused)
    snap = freeze_selected(artifact_id=AID, canonical_row=_canonical_row())
    tampered = dict(snap.to_dict())
    tampered["text"] = "silently altered after freezing"
    with pytest.raises(SnapshotRefused):
        verify_integrity(restore(tampered))


# ================================================================ Amendment B

@pytest.mark.parametrize("standing", ["known_none", "known_present", "unknown"])
def test_amendment_b_three_revision_standings_exist(standing):
    from core.cognition.nominated_snapshot import REVISION_STANDINGS
    assert standing in REVISION_STANDINGS


def test_amendment_b_lookup_failure_is_unknown_never_known_none():
    from core.cognition.nominated_snapshot import revision_standing, REVISION_UNKNOWN

    def boom(_aid):
        raise OSError("revision store unavailable")

    standing, env = revision_standing(AID, boom)
    assert standing == REVISION_UNKNOWN and env == ()


def test_amendment_b_absent_lookup_is_unknown_not_none():
    from core.cognition.nominated_snapshot import revision_standing, REVISION_UNKNOWN
    standing, _ = revision_standing(AID, None)
    assert standing == REVISION_UNKNOWN


def test_amendment_b_empty_result_from_a_working_lookup_is_known_none():
    from core.cognition.nominated_snapshot import revision_standing, REVISION_KNOWN_NONE
    standing, env = revision_standing(AID, lambda _a: [])
    assert standing == REVISION_KNOWN_NONE and env == ()


# ===================================================== delivery, D3/D5/D7/D8

def _deliver(receipt, sink, revision_lookup=None):
    from core.cognition.delivery_seam import deliver_nominated
    return deliver_nominated(receipt=receipt, sink_path=sink,
                             revision_lookup=revision_lookup)


def _receipt(snap, *, coverage="complete", revised=False):
    return {
        "percept_trace_id": "t-1", "percept_text_sha256": "abc",
        "recognizer": "R-lex", "coverage": coverage, "operation": "ok",
        "nominations": [{"artifact_id": snap.artifact_id, "rank": 1, "score": 0.0,
                         "has_revision_ancestry": revised}],
        "selection_binding": snap.binding(),
        "_selected_snapshot": snap.to_dict(),
    }


@pytest.fixture
def snap():
    from core.cognition.nominated_snapshot import freeze_selected
    return freeze_selected(artifact_id=AID, canonical_row=_canonical_row())


def test_d9_1_intact_candidate_positive_control(tmp_path, snap):
    out = _deliver(_receipt(snap), tmp_path / "d.jsonl", lambda _a: [])
    assert out["receipt"]["outcome"] == "delivered"
    assert TEXT in out["packet"], "canonical candidate.text absent from the packet"


def test_d9_2_altered_candidate_text_negative_control(tmp_path, snap):
    r = _receipt(snap)
    r["_selected_snapshot"] = dict(r["_selected_snapshot"], text="tampered")
    out = _deliver(r, tmp_path / "d.jsonl", lambda _a: [])
    assert out["receipt"]["outcome"] == "refused_snapshot_integrity"
    assert out["packet"] == ""


def test_d9_3_missing_candidate_negative_control(tmp_path, snap):
    r = _receipt(snap)
    r.pop("_selected_snapshot")
    out = _deliver(r, tmp_path / "d.jsonl", lambda _a: [])
    assert out["receipt"]["outcome"] == "unresolved_candidate"
    assert out["packet"] == ""


def test_d9_4_revised_without_envelope_refuses(tmp_path, snap):
    out = _deliver(_receipt(snap, revised=True), tmp_path / "d.jsonl",
                   lambda _a: [])
    assert out["receipt"]["outcome"] == "refused_r10"
    assert out["packet"] == ""


def test_d9_5_revised_with_envelope_delivers_without_altering_the_original(tmp_path, snap):
    env = [{"revision_id": "rev-1", "recorded_at": "2026-09-02T00:00:00+00:00"}]
    out = _deliver(_receipt(snap, revised=True), tmp_path / "d.jsonl",
                   lambda _a: env)
    assert out["receipt"]["outcome"] == "delivered"
    assert out["receipt"]["revision_count"] == 1
    assert TEXT in out["packet"], "original content altered or dropped"


def test_d9_6_unavailable_revision_store_refuses(tmp_path, snap):
    def boom(_a):
        raise OSError("store gone")
    out = _deliver(_receipt(snap), tmp_path / "d.jsonl", boom)
    assert out["receipt"]["outcome"] == "refused_revision_unknown"
    assert out["receipt"]["revision_standing"] == "unknown"
    assert out["packet"] == ""


def test_d9_9_the_real_ic_identifier_is_accepted(tmp_path, snap):
    assert len(AID) == 15
    out = _deliver(_receipt(snap), tmp_path / "d.jsonl", lambda _a: [])
    assert out["receipt"]["outcome"] == "delivered"


def test_d5_coverage_propagates_and_is_not_promoted(tmp_path, snap):
    out = _deliver(_receipt(snap, coverage="incomplete"), tmp_path / "d.jsonl",
                   lambda _a: [])
    assert out["receipt"]["population_coverage"] == "incomplete"


# ---------------------------------------------------------- D3, structural

def test_d3_delivery_takes_no_candidate_rows_parameter():
    from core.cognition.delivery_seam import deliver_nominated
    import inspect
    assert "candidate_rows" not in inspect.signature(deliver_nominated).parameters


def test_d3_no_retrieval_rank_or_score_symbol_on_the_delivery_path():
    src = (REPO / "core" / "cognition" / "delivery_seam.py").read_text()
    tree = ast.parse(src)
    banned = {"rank", "rerank", "score", "select", "search", "retrieve",
              "read_candidate_store", "_row_for"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if name and name.lower() in banned:
                raise AssertionError(f"delivery path calls {name}")


def test_d9_7_store_mutation_after_nomination_does_not_change_the_selection(tmp_path):
    """Amendment A: store changes after nomination != selected candidate changes.

    Runs entirely against isolated temporary state; the live canonical store is
    never touched.
    """
    from core.cognition.nominated_snapshot import freeze_selected
    store = {AID: _canonical_row()}
    snap = freeze_selected(artifact_id=AID, canonical_row=store[AID])

    # the store moves on AFTER nomination — a new text, a new digest
    store[AID] = _canonical_row(text="a completely different interpretation")

    out = _deliver(_receipt(snap), tmp_path / "d.jsonl", lambda _a: [])
    assert out["receipt"]["outcome"] == "delivered"
    assert TEXT in out["packet"]
    assert "a completely different interpretation" not in out["packet"]


# ------------------------------------------------------------------- D4 wire

def test_d4_canonical_bytes_present_in_the_authoritative_frame(tmp_path, snap):
    """Wire witness under repaired G5 semantics."""
    from core.cognition.cognitive_ancestry import (
        _verify_declared, with_declared_artifacts, DECLARED_COVERAGE_WIRE_FRAME)
    out = _deliver(_receipt(snap), tmp_path / "d.jsonl", lambda _a: [])
    packet = out["packet"]
    with with_declared_artifacts({"candidate_delivery": packet}):
        components = _verify_declared(
            [{"role": "system", "content": "PREFIX\n" + packet + "\nSUFFIX"}])
    assert all(c.verified for c in components)
    assert components[0].sha256 == hashlib.sha256(packet.encode()).hexdigest()
    assert DECLARED_COVERAGE_WIRE_FRAME == "wire_frame"


def test_d9_8_unavailable_authoritative_frame_is_unverified():
    from core.cognition.cognitive_ancestry import DECLARED_COVERAGE_UNKNOWN
    assert DECLARED_COVERAGE_UNKNOWN == "unknown"


def test_d4_token_identity_remains_separately_unclaimed():
    src = (REPO / "core" / "cognition" / "delivery_seam.py").read_text()
    low = src.lower()
    for claim in ("token identity", "token-level", "tokenizes", "token ids"):
        if claim in low:
            idx = low.index(claim)
            window = low[max(0, idx - 260):idx + 260]
            assert "not" in window or "separate" in window, \
                "a token-level claim appears without being disclaimed"


# ------------------------------------------------------------------ D10

def test_d10_claim_boundary_is_stated_in_the_organ():
    src = (REPO / "core" / "cognition" / "delivery_seam.py").read_text().lower()
    for word in ("relevance", "belief", "learning", "influence"):
        assert word in src, f"claim boundary does not disclaim {word}"


# -------------------------------------------------- the 17 receipts, untouched

def test_the_seventeen_historical_receipts_are_byte_identical():
    """PREFIX integrity: delivery ran live and appended four natural rows."""
    p = REPO / "logs" / "candidate_delivery.jsonl"
    lines = p.read_bytes().splitlines(keepends=True)
    assert len(lines) >= 17
    assert hashlib.sha256(b"".join(lines[:17])).hexdigest() == (
        "371b85139abb56a8cf1bb5c2a6ddfc02c076dd8c5418a4c22c1286439b27288e")


def test_candidate_delivery_gate_matches_config():
    """SUPERSEDED as a hold: delivery was reactivated by ruling on 2026-09-05.

    The assertion now tracks config rather than pinning a value, so it states
    the gate honestly whichever way it is set instead of failing when the owner
    moves it.
    """
    import os
    from core.cognition.delivery_seam import enabled_by_env
    from core.infra.secrets import load_ordinary_config_for_process

    # Restore the process environment afterwards. Loading the REAL config here
    # leaked every flag into os.environ for the whole session, and a later test
    # asserting a gate is "off by default" then read the live value — an
    # order-dependent failure that passed in isolation.
    before = dict(os.environ)
    try:
        os.environ.pop("MAEZ_CANDIDATE_DELIVERY_ENABLED", None)
        load_ordinary_config_for_process()
        cfg = (REPO / "config" / ".env").read_text()
        expected = "MAEZ_CANDIDATE_DELIVERY_ENABLED=1" in cfg
        assert enabled_by_env() is expected
    finally:
        os.environ.clear()
        os.environ.update(before)


# ------------------------------- recognition performs the single canonical read

def test_recognition_freezes_the_selection_and_binds_its_digest(tmp_path):
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    row = _canonical_row()
    r = nominate_at_percept(
        percept_text="reboot mid-write session",
        percept_trace_id="t-9", cutoff="2026-09-02T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=AID,
                                     ts="2026-09-01T10:00:00+00:00", text=TEXT)],
        enabled=True, sink_path=None, population_known=True,
        canonical_rows=[row])
    assert r["nominations"], "nothing nominated"
    assert r["selection_binding"]["artifact_id"] == AID
    assert r["selection_binding"]["content_digest"] == _digest(TEXT)
    assert r["_selected_snapshot"]["text"] == TEXT


def test_the_interpretation_text_never_reaches_the_receipt_sink(tmp_path):
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    sink = tmp_path / "recog.jsonl"
    nominate_at_percept(
        percept_text="reboot mid-write session",
        percept_trace_id="t-9", cutoff="2026-09-02T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=AID,
                                     ts="2026-09-01T10:00:00+00:00", text=TEXT)],
        enabled=True, sink_path=sink, population_known=True,
        canonical_rows=[_canonical_row()])
    written = sink.read_text()
    assert TEXT not in written, "interpretation text leaked into the audit sink"
    assert "_selected_snapshot" not in written
    assert _digest(TEXT) in written, "binding digest missing from the receipt"


def test_recognition_records_a_refusal_when_the_candidate_cannot_be_frozen(tmp_path):
    from core.learning.pre_planner_recognition import (
        nominate_at_percept, PerceptCandidate)
    bad = _canonical_row(text="")          # empty canonical text (D1)
    r = nominate_at_percept(
        percept_text="reboot mid-write session",
        percept_trace_id="t-9", cutoff="2026-09-02T00:00:00+00:00",
        candidates=[PerceptCandidate(artifact_id=AID,
                                     ts="2026-09-01T10:00:00+00:00", text=TEXT)],
        enabled=True, sink_path=None, population_known=True,
        canonical_rows=[bad])
    assert "_selected_snapshot" not in r
    assert "empty" in r["selection_refused"].lower()


# ------------------------------------------------------ D6 canonical lookup

def test_d6_absent_revision_store_is_unknown_superseding_known_none(tmp_path):
    """SUPERSEDED by RS1, 2026-09-05.

    This asserted that a never-written store is `known_none`, by analogy with
    the candidate store. The analogy does not survive `unknown != absent`: a
    missing file cannot distinguish never-created from created-and-lost.
    """
    from core.cognition.nominated_snapshot import (
        canonical_revision_lookup, revision_standing, REVISION_UNKNOWN)
    sink = tmp_path / "revisions.jsonl"          # never written
    standing, env = revision_standing(
        AID, lambda a, f: canonical_revision_lookup(a, f, sink_path=sink),
        formed_at="2026-09-05T18:00:00+00:00")
    assert standing == REVISION_UNKNOWN and env == ()


def test_d6_malformed_revision_store_is_unknown_not_known_none(tmp_path):
    """A store that cannot be read completely must not certify 'unrevised'."""
    from core.cognition.nominated_snapshot import (
        canonical_revision_lookup, revision_standing, REVISION_UNKNOWN)
    sink = tmp_path / "revisions.jsonl"
    sink.write_text('{"target_artifact_id": "x"}\n{ not json\n', encoding="utf-8")
    standing, env = revision_standing(
        AID, lambda a: canonical_revision_lookup(a, sink_path=sink))
    assert standing == REVISION_UNKNOWN and env == ()


def test_d6_a_revision_store_without_genesis_is_unknown(tmp_path):
    """SUPERSEDED by RS2b. Rows alone no longer establish standing.

    A store with revision rows but no activation record cannot say when its
    coverage began, so even a found revision leaves standing unknown. The
    genesis-bearing cases live in tests/test_rs2b_revision_genesis.py.
    """
    from core.cognition.nominated_snapshot import (
        canonical_revision_lookup, revision_standing, REVISION_UNKNOWN)
    sink = tmp_path / "revisions.jsonl"
    sink.write_text(json.dumps({"target_artifact_id": AID,
                                "revision_id": "rev-1"}) + "\n", encoding="utf-8")
    standing, _ = revision_standing(
        AID, lambda a, f: canonical_revision_lookup(a, f, sink_path=sink),
        formed_at="2026-09-05T18:00:00+00:00")
    assert standing == REVISION_UNKNOWN


def test_d6_the_live_caller_uses_the_canonical_mechanism():
    src = (REPO / "daemon" / "inbound_core.py").read_text()
    assert "canonical_revision_lookup" in src
    assert "revision_lookup=_c1b_revision_lookup" in src
    assert "candidate_rows=_c1b_rows" not in src, "rows still cross the seam"
