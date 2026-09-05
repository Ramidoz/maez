# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""RS1 + RS2b — revision coverage epochs.

    Unknown ≠ absent.

Genesis establishes PROSPECTIVE canonical coverage. It does not assert that no
revisions existed before activation, and it is organ metadata — never a
revision, never counted, never delivered, never seen by cognition.
"""
import hashlib
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]

GENESIS_AT = "2026-09-05T12:00:00+00:00"
PRE = "2026-09-01T10:00:00+00:00"     # before genesis
POST = "2026-09-05T18:00:00+00:00"    # after genesis
AID = "ic-6f026a7b8581"


@pytest.fixture
def store(tmp_path):
    """An armed store carrying exactly one genesis record."""
    from core.memory import revision_ancestry as ra
    p = tmp_path / "revision_ancestry.jsonl"
    ra.write_genesis(runtime_instance_id="test-instance", sink_path=p,
                     armed_at=GENESIS_AT)
    return p


def _canonical_digest(aid, text):
    """C1: the producer's contract, never a restated sha256(text).

    Fixtures that hand-authored a plain text hash were how the invented
    convention went unnoticed — they agreed with the verifier instead of the
    store.
    """
    from core.learning.interpretation_candidate import _digest
    return _digest({"candidate_id": aid, "text": text})


def _lookup(aid, formed_at, sink):
    from core.cognition.nominated_snapshot import canonical_revision_lookup
    return canonical_revision_lookup(aid, formed_at, sink_path=sink)


def _standing(aid, formed_at, sink):
    from core.cognition.nominated_snapshot import revision_standing
    return revision_standing(aid, lambda a, f: _lookup(a, f, sink),
                             formed_at=formed_at)


# ------------------------------------------------------------- RS1 / RS2b

def test_no_store_is_unknown_never_known_none(tmp_path):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    standing, env = _standing(AID, POST, tmp_path / "absent.jsonl")
    assert standing == REVISION_UNKNOWN and env == ()


def test_unreadable_store_is_unknown(store):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    store.write_text(store.read_text() + "{ not json\n", encoding="utf-8")
    assert _standing(AID, POST, store)[0] == REVISION_UNKNOWN


def test_missing_genesis_is_unknown(tmp_path):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    p = tmp_path / "revision_ancestry.jsonl"
    p.write_text(json.dumps({"target_artifact_id": AID,
                             "revision_id": "r1"}) + "\n", encoding="utf-8")
    assert _standing(AID, POST, p)[0] == REVISION_UNKNOWN


def test_conflicting_genesis_is_unknown(store):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    from core.memory import revision_ancestry as ra
    with store.open("a", encoding="utf-8") as h:
        h.write(json.dumps({"record": ra.GENESIS_KIND,
                            "armed_at": "2026-09-06T00:00:00+00:00",
                            "runtime_instance_id": "other"}) + "\n")
    assert _standing(AID, POST, store)[0] == REVISION_UNKNOWN


def test_unknown_formation_time_is_unknown(store):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    assert _standing(AID, "", store)[0] == REVISION_UNKNOWN
    assert _standing(AID, "not-a-timestamp", store)[0] == REVISION_UNKNOWN


def test_candidate_formed_before_genesis_is_unknown(store):
    from core.cognition.nominated_snapshot import REVISION_UNKNOWN
    assert _standing(AID, PRE, store)[0] == REVISION_UNKNOWN


def test_post_genesis_with_zero_revisions_is_known_none(store):
    from core.cognition.nominated_snapshot import REVISION_KNOWN_NONE
    standing, env = _standing(AID, POST, store)
    assert standing == REVISION_KNOWN_NONE and env == ()


def test_post_genesis_with_a_revision_is_known_present(store):
    from core.cognition.nominated_snapshot import REVISION_KNOWN_PRESENT
    with store.open("a", encoding="utf-8") as h:
        h.write(json.dumps({"target_artifact_id": AID, "revision_id": "r1",
                            "recorded_at": POST}) + "\n")
    standing, env = _standing(AID, POST, store)
    assert standing == REVISION_KNOWN_PRESENT and len(env) == 1


def test_genesis_at_exactly_the_boundary_is_covered(store):
    from core.cognition.nominated_snapshot import REVISION_KNOWN_NONE
    assert _standing(AID, GENESIS_AT, store)[0] == REVISION_KNOWN_NONE


# ------------------------------------------- genesis is organ metadata only

def test_genesis_is_never_counted_as_a_revision(store):
    from core.memory.revision_ancestry import revision_envelope
    env = revision_envelope(AID, sink_path=store)
    assert env["revisions"] == []


def test_genesis_never_enters_a_delivered_envelope(store, tmp_path):
    from core.cognition.nominated_snapshot import freeze_selected
    from core.cognition.delivery_seam import deliver_nominated
    text = "an interpretation formed after the organ was armed"
    row = {"candidate_id": AID, "nominated_at": POST,
           "nominator_identity": "formation_runtime",
           "source_type": "telegram_exchange",
           "provenance_source": "user_utterance", "trust_tier": "lived",
           "candidate": {"text": text, "derived_at": POST,
                         "source_finalized_at": POST,
                         "content_digest": _canonical_digest(AID, text)}}
    snap = freeze_selected(artifact_id=AID, canonical_row=row)
    receipt = {"percept_trace_id": "t", "percept_text_sha256": "a", "coverage": "complete",
               "recognizer": "R-lex",
               "nominations": [{"artifact_id": AID, "rank": 1, "score": 0.0,
                                "has_revision_ancestry": False}],
               "_selected_snapshot": snap.to_dict()}
    out = deliver_nominated(receipt=receipt, sink_path=tmp_path / "d.jsonl",
                            revision_lookup=lambda a, f: _lookup(a, f, store))
    assert out["receipt"]["outcome"] == "delivered"
    assert out["receipt"]["revision_count"] == 0
    assert "genesis" not in out["packet"].lower()
    assert "genesis" not in json.dumps(out["receipt"]).lower()


def test_the_live_ic_candidate_predating_genesis_is_not_special_cased(store, tmp_path):
    """It must refuse like anything else formed before the coverage epoch."""
    from core.cognition.nominated_snapshot import freeze_selected
    from core.cognition.delivery_seam import deliver_nominated
    text = "the pre-genesis interpretation"
    row = {"candidate_id": AID, "nominated_at": PRE,
           "nominator_identity": "formation_runtime", "source_type": "telegram_exchange",
           "provenance_source": "user_utterance", "trust_tier": "lived",
           "candidate": {"text": text, "derived_at": PRE,
                         "source_finalized_at": PRE,
                         "content_digest": _canonical_digest(AID, text)}}
    snap = freeze_selected(artifact_id=AID, canonical_row=row)
    receipt = {"percept_trace_id": "t", "percept_text_sha256": "a", "coverage": "complete",
               "recognizer": "R-lex",
               "nominations": [{"artifact_id": AID, "rank": 1, "score": 0.0,
                                "has_revision_ancestry": False}],
               "_selected_snapshot": snap.to_dict()}
    out = deliver_nominated(receipt=receipt, sink_path=tmp_path / "d.jsonl",
                            revision_lookup=lambda a, f: _lookup(a, f, store))
    assert out["receipt"]["outcome"] == "refused_revision_unknown"
    assert out["packet"] == ""


# ------------------------------------------------------------ lifecycle

def test_the_organ_is_armed_through_the_existing_live_sink_lifecycle():
    src = (REPO / "daemon" / "maez_daemon.py").read_text()
    assert "revision_ancestry" in src
    assert "live witness sink armed: revision_ancestry" in src


def test_genesis_write_is_idempotent(store):
    from core.memory import revision_ancestry as ra
    before = store.read_text()
    ra.write_genesis(runtime_instance_id="second", sink_path=store)
    assert store.read_text() == before, "a second arming wrote another genesis"


def test_claim_boundary_is_recorded_in_the_organ():
    src = (REPO / "core" / "memory" / "revision_ancestry.py").read_text().lower()
    assert "prospective" in src
    assert "pre-genesis" in src or "before activation" in src
    assert "tamper" in src
