"""TEST_ONLY · existing storage and projections, no model, promotion or live state."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from core.cognition.delivery_seam import deliver_nominated
from core.cognition.nominated_snapshot import admit_candidates, canonical_revision_lookup
from core.learning import formation_runtime, interpretation_candidate as ic
from core.learning.pre_planner_recognition import PerceptCandidate, nominate_at_percept
from core.learning.recovery_aperture import _read_candidate_store
from core.memory import revision_ancestry as revisions, root_ancestry as roots
from core.plastic import belief_ledger as beliefs, meaning_ledger as meaning


VIEW = "I thought the lantern workshop would open on Friday."
QUESTION = "Did the lantern workshop change its opening day?"
TARGET = "test-only-workshop-estimate"
BASIS = "test-only-workshop-report"
AT = "2026-12-02T12:00:00+00:00"


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _revision(target=TARGET, basis=BASIS, relation="contradicts", **updates):
    texts = {target: VIEW, basis: "Opening postponed."}
    body = dict(
        target_artifact_id=target,
        target_content_hash=_hash(VIEW),
        basis_artifact_ids=(basis,),
        basis_content_hashes=(_hash(texts[basis]),),
        relation_to_target=relation,
        revision_origin="other",
        actor="test-only-reviewer",
        created_at=datetime.now(UTC).isoformat(),
        resolver=texts.get,
    )
    return revisions.build(**(body | updates))


def _form(tmp_path, monkeypatch):
    source = tmp_path / "formation.jsonl"
    monkeypatch.setattr(formation_runtime, "_log_path", lambda: source)
    monkeypatch.setenv(formation_runtime.FORMATION_FLAG, "1")
    epoch = formation_runtime.ensure_epoch()
    revisions.write_genesis(sink_path=tmp_path / "revisions", armed_at=epoch["armed_at"])
    row = formation_runtime.run_formation_pass(
        trace_id="test-only-reply-trace",
        reply=VIEW,
        surface="telegram_surface",
        delivered_origin="model_output",
        audit_changed_output=False,
        role_violation=False,
        source_finalized_at=datetime.now(UTC).isoformat(),
        nominator=lambda text, trace: text,
    )
    assert row["outcome"] == "candidate_created"
    assert row["candidate"]["epistemic_state"] == "unadjudicated"
    assert row["candidate"]["identity_state"] == "unadopted"
    return row["candidate_id"]


def _deliver(root, question=QUESTION):
    # Same read, freeze and render sequence as daemon/inbound_core.py, isolated paths.
    rows, known = _read_candidate_store(root / "formation.jsonl")
    admitted, unresolved = admit_candidates(rows)
    assert known and not unresolved
    receipt = nominate_at_percept(
        percept_text=question,
        percept_trace_id="test-only-later-turn",
        cutoff=(datetime.now(UTC) + timedelta(seconds=1)).isoformat(),
        candidates=[
            PerceptCandidate(s.artifact_id, r["nominated_at"], s.text) for s, r in admitted
        ],
        canonical_rows=rows,
        population_known=known,
        enabled=True,
        sink_path=root / "recognition",
    )
    return deliver_nominated(
        receipt=receipt,
        sink_path=root / "delivery",
        revision_lookup=partial(canonical_revision_lookup, sink_path=root / "revisions"),
    )


@pytest.mark.parametrize("independent", [False, True])
def test_cold_interpretation_keeps_disagreement_and_only_provable_roots(
    tmp_path, monkeypatch, independent
):
    assert _deliver(tmp_path) is None  # no history
    target = _form(tmp_path, monkeypatch)
    original = (tmp_path / "formation.jsonl").read_bytes()
    sink = tmp_path / "revisions"
    assert revisions.record(_revision(), sink_path=sink)  # unrelated
    assert _deliver(tmp_path)["receipt"]["revision_count"] == 0

    # Two distinct retellings can share a single underlying observation.
    # Attribution is injected by the fixture, never inferred from the prose.
    observations = {
        BASIS: ({"type": "tool_observation"}, None),
        "test-only-second-report": ({"type": "tool_observation"}, None),
    }
    for n, relation in enumerate(("contradicts", "qualifies")):
        parent = "test-only-second-report" if independent and n else BASIS
        retelling = f"test-only-retelling-{n}"
        ancestry = roots.build(
            artifact_id=retelling,
            derivation_kind="reasoning",
            parent_ids=[parent],
            lookup=observations.get,
        )
        assert roots.record(ancestry, sink_path=tmp_path / "roots")
        before = sink.read_bytes()
        event = _revision(target, retelling, relation)
        assert revisions.record(event, sink_path=sink)
        assert sink.read_bytes().startswith(before)

    # Reopen through the normal reader with a new selection.
    out = _deliver(tmp_path)
    assert out["receipt"]["revision_count"] == 2
    assert out["receipt"]["is_independently_grounded_evidence"] is False
    assert out["receipt"]["still_current"] == "unknown"
    assert VIEW in out["packet"]
    assert out["packet"].index("revision: contradicts") < out["packet"].index("revision: qualifies")
    assert (tmp_path / "formation.jsonl").read_bytes() == original
    saved, _ = _read_candidate_store(tmp_path / "formation.jsonl")
    rows = canonical_revision_lookup(
        target, saved[0]["candidate"]["source_finalized_at"], sink_path=sink
    )
    lineage = {r["artifact_id"]: r for r in roots.read_all(sink_path=tmp_path / "roots")}
    support = roots.effective_independent_evidence(
        lineage[ref] for row in rows for ref in row["basis_artifact_ids"]
    )
    assert support["root_coverage_fraction"] == 1
    assert support["derived_artifacts"] == 2
    assert support["independent_authoritative_roots"] == (2 if independent else 1)


@pytest.mark.parametrize(
    "bad",
    ["ic-0123456789a", "ic-0123456789xz", "ic-0123456789ab…", "                ", 1234567890123456],
)
def test_display_or_coerced_identity_cannot_be_a_revision_target(bad):
    with pytest.raises(revisions.RevisionRejected):
        _revision(bad)


@pytest.mark.parametrize("damage", ["empty_row", "target_swap", "changed_relation", "missing_hash"])
def test_damaged_coverage_never_certifies_pristine_history(tmp_path, monkeypatch, damage):
    _form(tmp_path, monkeypatch)
    path = tmp_path / "revisions"
    damaged = _revision().to_dict()
    if damage == "empty_row":
        damaged = {}
    elif damage == "target_swap":
        damaged["target_artifact_id"] = "another-record-identity"
    elif damage == "changed_relation":
        damaged["relation_to_target"] = "supersedes"
    else:
        damaged["basis_content_hashes"] = []
    with path.open("a") as stream:
        stream.write(json.dumps(damaged) + "\n")
    out = _deliver(tmp_path)
    assert out["receipt"]["outcome"] == "refused_revision_unknown"
    assert out["packet"] == ""


@pytest.mark.parametrize("missing", [TARGET, BASIS, "none", "torn"])
def test_reopened_envelope_checks_current_bytes_and_keeps_both_revisions(tmp_path, missing):
    path = tmp_path / "ancestry"
    for relation in ("contradicts", "qualifies"):
        assert revisions.record(_revision(relation=relation), sink_path=path)
    texts = {TARGET: VIEW, BASIS: "Opening postponed."}
    assert (
        revisions.revision_envelope(TARGET, resolver=texts.get, sink_path=path)["coverage"]
        == "complete"
    )
    if missing == "torn":
        with path.open("a") as stream:
            stream.write("{")
    elif missing == "none":
        del texts[TARGET]
    else:
        texts[missing] += " Changed."
    prior = path.read_bytes()
    env = revisions.revision_envelope(TARGET, resolver=texts.get, sink_path=path)
    assert env["coverage"] == "partial"
    assert [r["relation_to_target"] for r in env["revisions"]] == ["contradicts", "qualifies"]
    assert env["artifact"] == texts.get(TARGET)  # R7 still shows the disputed artifact by ID
    if missing == BASIS:
        for found in env["bases"].values():
            assert found == [{"basis_artifact_id": BASIS, "artifact": None, "resolved": False}]
    assert path.read_bytes() == prior


def test_successor_cannot_reuse_identity_or_inherit_old_delivery_as_new():
    old = ic.intake(
        candidate_id=TARGET,
        text=VIEW,
        derived_at=AT,
        mechanism="test",
        derived_in_trace_id="old-turn",
        evidence_delivered_ids=(BASIS,),
    )
    with pytest.raises(ValueError):
        old.revise_as_new(candidate_id=TARGET, text="A later view", derived_at=AT)
    with pytest.raises(ValueError):
        ic.intake(
            candidate_id=TARGET, derived_from=TARGET, text=VIEW, derived_at=AT, mechanism="test"
        )
    new = old.revise_as_new(candidate_id="new-candidate", text="I am unsure now.", derived_at=AT)
    assert new.derived_from == TARGET
    assert not new.formed_in_trace_id and not new.ancestry.evidence_delivered_ids
    assert old.ancestry.evidence_delivered_ids == (BASIS,)
    assert new.nominated_at == new.candidate_created_at == AT
    assert (new.epistemic_state, new.identity_state) == ("unadjudicated", "unadopted")


def _claim(ledger, mid, source, ref, text=VIEW, domain="verifiable_world"):
    return ledger.record_claim(
        "workshop", text, domain=domain, source_memory_id=mid, source_kind=source, source_ref=ref
    )


def _check(ledger, cid, ref, verdict="confirmed", **kw):
    return ledger.record_verification(
        cid, verdict=verdict, verifier_kind="tool_execution", evidence_ref=ref, **kw
    )


@pytest.mark.parametrize("independent", [False, True])
def test_relabelled_source_is_not_an_independent_calibration_trial(tmp_path, independent):
    db = tmp_path / "belief.db"
    ledger = beliefs.BeliefLedger(db_path=db)
    original = _claim(ledger, "first", "peer", BASIS)
    echo = _claim(ledger, "repetition", "peer", BASIS)
    other = _claim(ledger, "new-note", "maez_self", "separate" if independent else BASIS)
    assert ledger.get_claim(original).forecast_open
    assert not ledger.get_claim(echo).forecast_open
    for cid in (original, echo, other):
        assert _check(ledger, cid, "one-measurement", observed_truth="Friday")
    cold = beliefs.BeliefLedger(db_path=db)
    assert cold.snapshot_memory_epistemic() == ledger.snapshot_memory_epistemic()
    assert cold.source_calibration("peer").trials == 1
    assert cold.source_calibration("maez_self").trials == int(independent)
    assert cold.get_claim(other).status == "confirmed"
    assert not cold.unresolved_conflicts()


def test_memory_rebinding_cannot_launder_a_verification_reference(tmp_path):
    path = tmp_path / "belief.db"
    ledger = beliefs.BeliefLedger(db_path=path)
    cid = _claim(ledger, "one", "peer", BASIS)
    cold = beliefs.BeliefLedger(db_path=path)
    assert _claim(cold, "one", "peer", BASIS) == cid
    with pytest.raises(ValueError):
        _claim(cold, "one", "peer", "different")
    assert not _check(cold, cid, BASIS)
    assert _check(cold, cid, "receipt")
    for mid, ref in (("receipt", "new-root"), ("other", "receipt")):
        with pytest.raises(ValueError):
            _claim(ledger, mid, "tool_witness", ref)
    assert cold.rebuild_from_ledger() == 2


def test_automatic_supersession_cannot_link_a_refutation_to_identical_content(tmp_path):
    db = tmp_path / "belief.db"
    book = beliefs.BeliefLedger(db_path=db)
    first = _claim(book, "old", "peer", BASIS)
    second = _claim(book, "new", "workshop", "another")
    assert _check(book, second, "observation-a")
    assert not _check(book, first, "observation-b", "refuted", superseding_claim_id=second)
    assert _check(book, first, "observation-b", "refuted")
    cold = beliefs.BeliefLedger(db_path=db)
    assert cold.get_claim(first).status == "refuted"
    assert cold.get_claim(second).status == "confirmed"
    assert cold.get_claim(first).superseded_by is None


def test_authenticated_correction_and_advice_never_become_verifications(tmp_path):
    db = tmp_path / "meaning.db"
    book = meaning.MeaningLedger(db_path=db)
    cue = "lantern workshop"
    target = meaning.TargetRef("entity", "workshop-test-only")
    correction = meaning.CorrectionEvent("corr", "owner", "standing", cue, "confirm", binds=target)
    with pytest.raises(PermissionError):
        book.record_correction(correction, owner_authenticated=False)
    with pytest.raises(ValueError):
        book.record_correction(replace(correction, speaker_id="peer"), owner_authenticated=True)
    advice = meaning.AdviceEvent("advice", "fixture", "owner", "standing", cue, target, _hash(VIEW))
    with pytest.raises(ValueError):
        book.record_advice(replace(advice, evidential_weight=1.0))
    book.record_advice(advice)
    assert meaning.MeaningLedger(db_path=db).resolve(cue).target is None
    book.record_correction(correction, owner_authenticated=True)
    before = book.snapshot()
    book.record_advice(replace(advice, event_id="advice-2"))
    assert meaning.MeaningLedger(db_path=db).snapshot() == before
    assert book.resolve(cue).target == target
    world = beliefs.BeliefLedger(db_path=tmp_path / "belief.db")
    personal = _claim(world, "testimony", "owner", "corr", domain="personal_testimony")
    assert not _check(world, personal, "observed")
    assert world.source_calibration("owner").trials == 0
    assert world.get_claim(personal).status == "unverified"


def test_cold_interpreter_replays_challenges_without_a_second_writer(tmp_path, monkeypatch):
    aid = _form(tmp_path, monkeypatch)
    store = tmp_path / "revisions"
    event = _revision(aid)
    assert revisions.record(event, sink_path=store)
    assert not revisions.record(replace(event, target_artifact_id=TARGET), sink_path=store)
    # Exercise the actual Python reader after all in-process producer state is gone.
    script = """
import sys, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from core.learning.recovery_aperture import _read_candidate_store
from core.cognition.nominated_snapshot import admit_candidates, canonical_revision_lookup
from core.cognition.delivery_seam import deliver_nominated
from functools import partial
root = Path(sys.argv[2])
rows, known = _read_candidate_store(root / "formation.jsonl")
admitted, refused = admit_candidates(rows)
assert known and not refused
(snap, _), = admitted
lookup = partial(canonical_revision_lookup, sink_path=root / "revisions")
rev, = lookup(snap.artifact_id, snap.source_finalized_at)
receipt = {"nominations": [{"artifact_id": snap.artifact_id, "has_revision_ancestry": True}],
           "_selected_snapshot": snap.to_dict()}
out = deliver_nominated(receipt=receipt, sink_path=root / "cold-delivery", revision_lookup=lookup)
assert snap.text in out["packet"] and rev["revision_id"] in out["packet"]
print(json.dumps([snap.artifact_id, rev["revision_id"]]))
"""
    result = subprocess.check_output(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(__file__).resolve().parents[1]),
            str(tmp_path),
        ],
        cwd=tmp_path,
        text=True,
        timeout=20,
    )
    assert json.loads(result) == [aid, event.revision_id]


def test_corrupt_reopen_cannot_stamp_another_coverage_epoch(tmp_path):
    path = tmp_path / "revisions"
    revisions.write_genesis(sink_path=path, armed_at=AT)
    with path.open("a") as stream:
        stream.write("{}\n")
    before = path.read_bytes()
    with pytest.raises(revisions.RevisionStoreUnreadable):
        revisions.write_genesis(sink_path=path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("wrong", [None, 1234, " old "])
def test_candidate_id_cannot_be_coerced_to_another_artifacts_name(wrong):
    with pytest.raises(ValueError):
        ic.intake(candidate_id=wrong, text=VIEW, derived_at=AT, mechanism="test")


def test_one_measurement_cannot_change_selection_or_score_a_retelling(tmp_path):
    db = tmp_path / "belief.db"
    book = beliefs.BeliefLedger(db_path=db)
    mine = _claim(book, "one", "maez_self", "first-source")
    peer = _claim(book, "two", "peer", "independent-source")
    assert _check(book, mine, "receipt", self_selected=True, observed_truth="Friday")
    again = beliefs.BeliefLedger(db_path=db)
    assert not _check(again, peer, "receipt", self_selected=False, observed_truth="Friday")
    assert _check(again, peer, "receipt", self_selected=True, observed_truth="Friday")
    assert again.source_calibration("peer").trials == 0
    assert again.source_calibration("maez_self").trials == 0
    assert again.get_claim(peer).status == "confirmed"


def test_malformed_identity_does_not_alias_a_real_claim_or_its_source(tmp_path):
    book = beliefs.BeliefLedger(db_path=tmp_path / "belief.db")
    cid = _claim(book, "note", "peer", "first-source")
    assert cid == 1
    assert book.get_claim(True) is None
    assert book.get_claim(1.0) is None
    with pytest.raises(ValueError):
        _claim(book, " source ", "peer", "other")
    assert not _check(book, True, "verification")


@pytest.mark.parametrize("answer", ["Friday", None])
def test_a_prior_measurement_is_not_a_prospective_trial_after_restart(tmp_path, answer):
    db = tmp_path / "belief.db"
    book = beliefs.BeliefLedger(db_path=db)
    first = _claim(book, "first", "peer", BASIS)
    before = _claim(book, "second", "workshop", "test-only-2")
    assert _check(book, first, "earlier", "inconclusive", observed_truth=answer)
    again = beliefs.BeliefLedger(db_path=db)
    late = _claim(again, "later", "maez_self", "test-only-3")
    assert again.get_claim(late).forecast_open == (answer is None)
    assert _check(again, late, "earlier", observed_truth=answer)
    assert _check(again, before, "earlier", observed_truth=answer)
    cold = beliefs.BeliefLedger(db_path=db)
    assert cold.get_claim(late).status == "confirmed"
    assert cold.source_calibration("maez_self").trials == 0
    assert cold.source_calibration("workshop").trials == 1


@pytest.mark.parametrize("append_genesis", [True, False])
def test_append_after_valid_unterminated_row_preserves_disagreement(tmp_path, append_genesis):
    sink = tmp_path / "ancestry"
    original = _revision().to_dict()
    raw = json.dumps(original).encode()
    sink.write_bytes(raw)
    if append_genesis:
        second = revisions.write_genesis(sink_path=sink, armed_at=AT)
    else:
        event = _revision(relation="qualifies")
        assert revisions.record(event, sink_path=sink)
        second = event.to_dict()
    assert sink.read_bytes().startswith(raw)
    assert revisions.read_all(sink_path=sink) == [original, second]
    assert revisions.read_all_strict(sink_path=sink) == [original, second]


@pytest.mark.parametrize("extra", [{"resolver": False}, {"note": None}])
def test_corrupt_event_body_cannot_be_healed_by_constructor_defaults(tmp_path, extra):
    sink = tmp_path / "ancestry"
    sink.write_text(json.dumps(_revision().to_dict() | extra) + "\n")
    with pytest.raises(revisions.RevisionStoreUnreadable):
        revisions.read_all_strict(sink_path=sink)


def test_reopened_reference_chain_is_one_source_for_the_same_later_question(tmp_path):
    db = tmp_path / "belief.db"
    book = beliefs.BeliefLedger(db_path=db)
    for mid, source in (("old-note", BASIS), ("retelling", "old-note")):
        book.record_claim(
            "earlier",
            VIEW,
            source_kind="peer",
            domain="verifiable_world",
            source_memory_id=mid,
            source_ref=source,
        )
    cold = beliefs.BeliefLedger(db_path=db)
    first = _claim(cold, "current", "peer", BASIS)
    last = _claim(cold, "later-note", "maez_self", "retelling")
    assert cold.get_claim(first).forecast_open
    assert not cold.get_claim(last).forecast_open
    assert _check(cold, first, "test-only-measurement")
    assert _check(cold, last, "test-only-measurement")
    assert cold.source_calibration("peer").trials == 1
    assert cold.source_calibration("maez_self").trials == 0


@pytest.mark.parametrize(
    "missing", [{"actor": None}, {"created_at": None}, {"created_at": "2026-12-25T10:00:00"}]
)
def test_missing_actor_or_unknown_instant_cannot_mint_a_revision(missing):
    with pytest.raises(revisions.RevisionRejected):
        _revision(**missing)


def test_false_membership_is_not_a_resolved_artifact():
    ev = _revision(resolver=lambda key: key in {})
    assert (ev.target_resolved, ev.basis_resolved) == (False, (False,))
    present = _revision(resolver=lambda key: key in {TARGET, BASIS})
    assert (present.target_resolved, present.basis_resolved) == (True, (True,))


def test_two_actual_fixture_reads_and_a_replay_keep_the_inference_unadjudicated(
    tmp_path, monkeypatch
):
    from core.actions import execution_identity as execution
    from core.learning.technical_experience import TechnicalExperience

    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    notebook = tmp_path / "technical"
    notebook.mkdir(mode=0o700)
    journal = notebook / "timings"
    scope = dict(provenance="test", actions=("read_file",))
    ids = []
    with TechnicalExperience(journal, **scope) as organ:
        for n in range(2):
            sample = tmp_path / f"notice-{n}"
            sample.write_text("test-only workshop notice")
            ref = execution.new_root_id()
            ids.append(ref)
            assert organ.prepare(ref, "read_file")["support_count"] == n
            start = time.time()
            output = sample.read_text()
            receipt = execution.build_execution_receipt(
                execution_root_id=ref,
                action="read_file",
                params={"path": sample.name},
                tier=0,
                authority_decision="permitted",
                execution_started=True,
                execution_completed=True,
                result_status="success",
                started_at=start,
                ended_at=time.time(),
                output=output,
            )
            assert not organ.observe(receipt, persisted=False)
            assert execution.record_execution_receipt(receipt, sink_path=notebook / "receipts")
            assert organ.observe(receipt, persisted=True)
            assert not organ.observe(receipt, persisted=True)
        packet = organ.planner_packet()
    with TechnicalExperience(journal, create=False, **scope) as cold:
        assert cold.planner_packet() == packet
        assert cold.prepare(ids[0], "read_file") is None
    (item,) = json.loads(packet.splitlines()[-1])
    inference = item["technical_projection"]["inference"]
    assert inference["source_ids"] == ids and inference["support_count"] == 2
    assert inference["standing"] == "unadjudicated"
    envelope = item["envelope"]
    assert envelope["trust_tier"] == "untrusted"
    assert envelope["is_independently_grounded_evidence"] is False
    (revision,) = envelope["revision_envelope"]
    assert revision["revision_origin"] == "sensor_evidence"
    assert revision["basis_artifact_ids"] == ids[1:]


@pytest.mark.parametrize("membership", [False, True])
def test_genesis_only_membership_is_not_coverage_of_target_bytes(tmp_path, membership):
    path = tmp_path / "ancestry"
    revisions.write_genesis(sink_path=path, armed_at=AT)
    env = revisions.revision_envelope(TARGET, sink_path=path, resolver=lambda _: membership)
    assert env["coverage"] == "partial"
    assert env["artifact"] is None
    assert env["revisions"] == []


def test_historical_challenge_stays_visible_with_partial_coverage(tmp_path):
    path = tmp_path / "ancestry"
    revisions.write_genesis(sink_path=path, armed_at=AT)
    legacy = {"revision_id": "test-only-legacy", "target_artifact_id": TARGET, "recorded_at": AT}
    with path.open("a") as stream:
        stream.write(json.dumps(legacy) + "\n")
    assert canonical_revision_lookup(TARGET, AT, sink_path=path) == [legacy]
    env = revisions.revision_envelope(TARGET, sink_path=path, resolver={TARGET: VIEW}.get)
    assert env["coverage"] == "partial"
    assert env["revisions"] == [legacy]


def test_origin_disclosed_between_predictions_cannot_count_twice(tmp_path):
    db = tmp_path / "belief.db"
    book = beliefs.BeliefLedger(db_path=db)
    first = _claim(book, "current", "peer", "old-note")
    book.record_claim(
        "other",
        VIEW,
        source_kind="workshop",
        domain="verifiable_world",
        source_memory_id="old-note",
        source_ref=BASIS,
    )
    cold = beliefs.BeliefLedger(db_path=db)
    echo = _claim(cold, "echo", "maez_self", BASIS)
    assert not cold.get_claim(echo).forecast_open
    assert _check(cold, first, "test-only-measurement")
    assert _check(cold, echo, "test-only-measurement")
    assert cold.source_calibration("peer").trials == 1
    assert cold.source_calibration("maez_self").trials == 0
