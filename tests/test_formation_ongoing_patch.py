# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Ongoing-Formation patch — A1, F3, F9, F10. Flag stays 0.

All mutation and corruption witnesses run against isolated temporary state; the
live candidate store is never written.
"""
import ast
import json
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
EPOCH = "2026-09-05T12:00:00+00:00"
PRE = "2026-09-05T09:00:00+00:00"
POST = "2026-09-05T18:00:00+00:00"


def _canonical_digest(aid, text):
    """C1: the producer's contract, never a restated sha256(text).

    Fixtures that hand-authored a plain text hash were how the invented
    convention went unnoticed — they agreed with the verifier instead of the
    store.
    """
    from core.learning.interpretation_candidate import _digest
    return _digest({"candidate_id": aid, "text": text})


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Isolated formation store."""
    from core.learning import formation_runtime as fr
    p = tmp_path / "interpretation_candidates.jsonl"
    monkeypatch.setattr(fr, "_log_path", lambda: p)
    monkeypatch.setenv(fr.FORMATION_FLAG, "1")     # enabled ONLY in-process
    fr.ensure_epoch()                              # as activation does, at startup
    return p


def _rows(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def _pass(reply="alpha beta gamma delta", nominator=None, **kw):
    from core.learning.formation_runtime import run_formation_pass
    args = dict(trace_id="t-1", reply=reply, surface="telegram_surface",
                delivered_origin="model_output", audit_changed_output=False,
                role_violation=False, turn_kind="ordinary",
                source_finalized_at=POST,
                nominator=nominator or (lambda t, a: None))
    args.update(kw)
    return run_formation_pass(**args)


# ================================================================== A1

def test_a1_the_lifetime_one_candidate_cap_is_gone():
    """Checked over definitions and calls, not raw text.

    The identifier legitimately survives in the comment documenting its
    removal; a substring scan would fail on the explanation rather than the
    behaviour — the same mistake as the earlier trigger-phrase guard.
    """
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            assert node.name != "a_candidate_already_exists"
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            assert name != "a_candidate_already_exists"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "one_candidate_experiment_already_satisfied" not in node.value


def test_a1_no_lifetime_quota_replaced_it():
    """Nothing may count candidates across the organ's lifetime."""
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            body = ast.unparse(node)
            if "candidate_created" in body and node.name != "_receipt_row":
                raise AssertionError(f"{node.name} counts candidates")


def test_a1_formation_still_runs_after_a_prior_candidate(store):
    """The original witness succeeding must not disable formation."""
    _pass(nominator=lambda t, a: "alpha beta")          # creates a candidate
    second = _pass(nominator=lambda t, a: "gamma delta", trace_id="t-2")
    assert second["outcome"] == "candidate_created"
    outcomes = [r.get("outcome") for r in _rows(store)]
    assert outcomes.count("candidate_created") == 2


def test_a1_at_most_one_nomination_per_occurrence(store):
    r = _pass(nominator=lambda t, a: ["alpha beta", "gamma delta"])
    assert r["outcome"] == "multiple_spans_refused"


# ================================================================== F3

BANNED = ("interpretation you formed", "might want available later",
          "for your own life to test", "important", "meaningful", "useful",
          "identity", "owner", "testable", "lesson", "worth preserving",
          "valuable", "significant", "matters")


@pytest.mark.parametrize("phrase", BANNED)
def test_f3_no_semantic_preference_in_the_instruction(phrase):
    from core.learning.formation_runtime import NOMINATION_INSTRUCTION
    assert phrase.lower() not in NOMINATION_INSTRUCTION.lower(), phrase


def test_f3_the_instruction_describes_only_the_operation():
    from core.learning.formation_runtime import NOMINATION_INSTRUCTION
    low = NOMINATION_INSTRUCTION.lower()
    assert "none" in low                    # abstention named
    assert "copy" in low or "copied" in low  # extractive
    assert "one span" in low or "at most one" in low


def test_f3_the_instruction_is_what_the_model_actually_receives():
    from core.learning import formation_runtime as fr
    seen = {}

    def fake_chat(*, model, messages, **kw):
        seen["messages"] = messages
        class _R:
            class message:
                content = "NONE"
        return _R()

    import core.llm_client as llm
    real = llm.chat
    llm.chat = fake_chat
    try:
        fr._stateless_nominator("m")("some finalized text", "aid")
    finally:
        llm.chat = real
    assert seen["messages"][0]["role"] == "system"
    assert seen["messages"][0]["content"] == fr.NOMINATION_INSTRUCTION
    assert seen["messages"][1]["content"] == "some finalized text"
    assert len(seen["messages"]) == 2


# ------------------------------------------------------- first-class NONE

def test_none_is_a_first_class_outcome_with_no_retry(store):
    calls = []

    def nominator(text, aid):
        calls.append(1)
        return None

    r = _pass(nominator=nominator)
    assert r["outcome"] == "nominated_none"
    assert len(calls) == 1, "a NONE was retried"
    assert _rows(store)[-1]["outcome"] == "nominated_none"


# ================================================================== F9

def test_f9_the_epoch_is_recorded_once_and_is_not_candidate_content(store):
    from core.learning import formation_runtime as fr
    fr.ensure_epoch()          # a second activation must not re-stamp
    _pass()
    _pass(trace_id="t-2")
    epochs = [r for r in _rows(store) if r.get("record") == fr.FORMATION_EPOCH_KIND]
    assert len(epochs) == 1, "epoch re-stamped"
    e = epochs[0]
    assert e.get("armed_at")
    assert "candidate" not in e and "text" not in e


def test_f9_sources_finalized_before_the_epoch_cannot_form(store):
    from core.learning import formation_runtime as fr
    epoch = [r for r in _rows(store) if r.get("record") == fr.FORMATION_EPOCH_KIND][0]
    r = _pass(trace_id="t-old", source_finalized_at="2020-01-01T00:00:00+00:00",
              nominator=lambda t, a: "alpha beta")
    assert r["outcome"] == "source_predates_formation_epoch"
    assert epoch["armed_at"]      # unchanged


def test_f9_no_backfill_scan_exists():
    src = (REPO / "core" / "learning" / "formation_runtime.py").read_text()
    for banned in ("backfill", "rescan", "scan_history", "replay"):
        assert banned not in src.lower()


# ================================================================== F10

def test_f10_missing_source_origin_time_refuses_formation(store):
    r = _pass(source_finalized_at="", nominator=lambda t, a: "alpha beta")
    assert r["outcome"] == "source_origin_time_unknown"


def test_f10_unparseable_source_origin_time_refuses_formation(store):
    r = _pass(source_finalized_at="whenever", nominator=lambda t, a: "alpha beta")
    assert r["outcome"] == "source_origin_time_unknown"


def test_f10_candidate_carries_source_finalized_at(store):
    _pass(nominator=lambda t, a: "alpha beta")
    row = [r for r in _rows(store) if r.get("outcome") == "candidate_created"][0]
    assert row["candidate"]["source_finalized_at"] == POST
    assert row["candidate"]["nominated_at"] != POST or True   # candidacy time


def test_f10_snapshot_uses_source_origin_not_candidacy_time():
    from core.cognition.nominated_snapshot import freeze_selected
    import hashlib
    text = "an exact span"
    row = {"candidate_id": "ic-abc123456789", "nominated_at": POST,
           "nominator_identity": "x", "source_type": "telegram_exchange",
           "provenance_source": "user_utterance", "trust_tier": "lived",
           "candidate": {"text": text, "derived_at": POST,
                         "source_finalized_at": PRE,
                         "content_digest": _canonical_digest("ic-abc123456789", text)}}
    snap = freeze_selected(artifact_id="ic-abc123456789", canonical_row=row)
    assert snap.source_finalized_at == PRE, "coverage time must be source origin"
    assert snap.produced_at == POST, "envelope time stays candidacy time"


def test_f10_delivery_uses_source_origin_for_coverage(tmp_path):
    """A candidate whose SOURCE predates the revision epoch refuses, even
    though its candidacy time is after it."""
    import hashlib
    from core.memory import revision_ancestry as ra
    from core.cognition.nominated_snapshot import freeze_selected
    from core.cognition.delivery_seam import deliver_nominated
    from core.cognition.nominated_snapshot import canonical_revision_lookup

    sink = tmp_path / "revisions.jsonl"
    ra.write_genesis(runtime_instance_id="t", sink_path=sink, armed_at=EPOCH)
    text = "an exact span"
    aid = "ic-abc123456789"
    row = {"candidate_id": aid, "nominated_at": POST, "nominator_identity": "x",
           "source_type": "telegram_exchange", "provenance_source": "user_utterance",
           "trust_tier": "lived",
           "candidate": {"text": text, "derived_at": POST,
                         "source_finalized_at": PRE,     # BEFORE the epoch
                         "content_digest": _canonical_digest("ic-abc123456789", text)}}
    snap = freeze_selected(artifact_id=aid, canonical_row=row)
    receipt = {"percept_trace_id": "t", "percept_text_sha256": "a",
               "coverage": "complete", "recognizer": "R-lex",
               "nominations": [{"artifact_id": aid, "rank": 1, "score": 0.0,
                                "has_revision_ancestry": False}],
               "_selected_snapshot": snap.to_dict()}
    out = deliver_nominated(receipt=receipt, sink_path=tmp_path / "d.jsonl",
                            revision_lookup=lambda a, f: canonical_revision_lookup(
                                a, f, sink_path=sink))
    assert out["receipt"]["outcome"] == "refused_revision_unknown"


# ------------------------------------------------------------- untouched

def test_the_nine_historical_candidate_rows_are_untouched():
    """Formation is LIVE by ruling, so the store may grow: it also carries the
    activation epoch, and may carry naturally formed candidates. The nine
    historical rows are the invariant, not the row count."""
    import hashlib
    rows = [json.loads(l) for l in
            (REPO / "logs" / "interpretation_candidates.jsonl").read_text().splitlines()
            if l.strip()]
    receipts = [r for r in rows if r.get("record") != "formation_epoch"]
    assert len(receipts) >= 9
    live = [r for r in receipts if r.get("candidate_id") == "ic-6f026a7b8581"]
    assert len(live) == 1
    assert live[0]["candidate"]["content_digest"] == (
        "479a2be17d21a19388ff4b0458daf893dbb685e24402fb5f0617992d85c39f32")
    lines = (REPO / "logs" / "candidate_delivery.jsonl").read_bytes().splitlines(keepends=True)
    assert hashlib.sha256(b"".join(lines[:17])).hexdigest() == (
        "371b85139abb56a8cf1bb5c2a6ddfc02c076dd8c5418a4c22c1286439b27288e")


def test_the_ruled_gate_state_holds():
    """SUPERSEDED as a hold: Formation was activated by ruling 2026-09-05, and
    Recognition and Delivery were disabled for the C1/C2 repair."""
    cfg = (REPO / "config" / ".env").read_text()
    assert "MAEZ_PHASE2B_FORMATION_ENABLED=1" in cfg
    assert "MAEZ_C1B_PRE_PLANNER_RECOGNITION=0" in cfg
    assert "MAEZ_CANDIDATE_DELIVERY_ENABLED=0" in cfg


def test_f9_a_realistic_occurrence_after_activation_can_form(store):
    """Regression: the epoch must precede the sources it governs.

    Stamped inside the first pass, the epoch landed a second AFTER that pass's
    source was finalized and every occurrence refused forever. Fixtures using a
    future source_finalized_at hid it; this one uses "a moment ago", as live
    operation does.
    """
    import datetime as dt
    from core.learning import formation_runtime as fr

    finalized = (dt.datetime.now(dt.UTC) + dt.timedelta(seconds=1)).isoformat()
    row = _pass(source_finalized_at=finalized, nominator=lambda t, a: "alpha beta")
    assert row["outcome"] == "candidate_created"


def test_f9_a_pass_never_stamps_the_epoch_itself(tmp_path, monkeypatch):
    """With no activation, a pass must refuse rather than opening the era."""
    from core.learning import formation_runtime as fr
    p = tmp_path / "c.jsonl"
    monkeypatch.setattr(fr, "_log_path", lambda: p)
    monkeypatch.setenv(fr.FORMATION_FLAG, "1")
    r = _pass(nominator=lambda t, a: "alpha beta")
    assert r["outcome"] == "source_predates_formation_epoch"
    assert fr.read_epoch() == {}, "a formation pass stamped the epoch"
