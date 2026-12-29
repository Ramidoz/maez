"""Decision 23 / ADR 0024. Real local reads, scripted nominations, no trained model."""

from contextlib import closing
import json
import random
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.learning import consequence_memory as cm, ordinary_experience as ordinary
from core.plastic.belief_ledger import BeliefLedger
from tests.test_deliberate_web_search import engine as engine

CLASSES = {
    "owner_testimony",
    "owner_consent",
    "independent_observation",
    "experienced_consequence",
    "maez_reflection",
}


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch, tmp_path):
    # Before engine/daemon imports, including a standalone invocation.
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path))
    for directory in ("core", "skills", "daemon", "scripts", "memory", "logs"):
        (tmp_path / directory).mkdir()
    monkeypatch.setenv("MAEZ_DISABLE_FILE_LOG", "1")
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(cm, "DB_PATH", tmp_path / "consequences.db")
    monkeypatch.setattr(ordinary, "ROOT", tmp_path / "notes")


def verify(ledger, cid, ref, truth, verdict="confirmed", **kwargs):
    return ledger.record_verification(
        cid,
        verifier_kind="tool_execution",
        evidence_ref=ref,
        verdict=verdict,
        observed_truth=truth,
        **kwargs,
    )


def test_restatement_and_reworded_receipts_do_not_signal_a_new_development(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "beliefs.db")

    def claim(words):
        return ledger.record_claim("route", words, domain="verifiable_world", source_kind="peer")

    cid = claim("Route completed")
    assert verify(ledger, cid, "one", "It worked.")
    revision = ledger.revision_seq
    assert verify(ledger, cid, "two", "Success on another attempt")
    assert ledger.revision_seq == revision
    repeated = claim("Route completed")
    assert ledger.revision_seq == revision and not ledger.unresolved_conflicts()
    assert verify(ledger, repeated, "three", "Passed again")
    assert ledger.revision_seq == revision and not ledger.unresolved_conflicts()
    assert verify(ledger, cid, "four", "unavailable", "refuted")
    assert ledger.revision_seq > revision
    revision = ledger.revision_seq
    assert verify(ledger, cid, "five", "another failure", "refuted")
    ledger.rebuild_from_ledger()
    assert ledger.revision_seq == revision


@pytest.mark.parametrize("kind", sorted(CLASSES))
def test_a_source_label_cannot_declare_world_evidence(tmp_path, kind):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    with pytest.raises(ValueError):
        ledger.record_claim("route", "working", domain="verifiable_world", source_kind=kind)
    assert ledger.revision_seq == 0


def test_class_separation_preserves_both_opinions_and_protects_personal_experience(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "beliefs.db")
    cid = ledger.record_claim("route", "working", domain="verifiable_world", source_kind="peer")
    for index in range(3):
        assert verify(ledger, cid, f"check:{index}", False, "refuted")
    fixed = ledger.get_claim(cid)
    revision = ledger.revision_seq
    for i, (opinion, permission) in enumerate(
        [("it works fine", "granted"), ("it's broken", "denied")]
    ):
        for kind, domain, value in (
            ("owner_testimony", "personal_testimony", opinion),
            ("owner_consent", "owner_consent", permission),
            ("maez_reflection", "self_observation", "I wonder if it works"),
        ):
            note = ledger.record_claim("route", value, domain=domain, source_kind=kind)
            assert ledger.get_claim(note).evidence_class == kind
            assert ledger.get_claim(note).matches(value)
            assert not verify(ledger, note, f"mechanical:{note}", True)
            assert not verify(
                ledger, cid, f"link:{note}", False, "refuted", superseding_claim_id=note
            )
            assert not ledger.record_verification(
                cid, verdict="confirmed", verifier_kind=kind, evidence_ref=f"opinion:{note}"
            )
        view = ledger.evidence_for("route")
        assert set(view) == CLASSES
        assert len(view["owner_testimony"]) == len(view["owner_consent"]) == i + 1
        assert view["owner_consent"][-1]["decision"] == permission
        assert view["maez_reflection"][-1]["standing"] == "provisional"
        assert ledger.get_claim(cid) == fixed and ledger.revision_seq == revision
        assert ledger.source_calibration("peer").trials == 1
        assert not ledger.unresolved_conflicts()
    assert verify(ledger, cid, "repaired", True)
    assert ledger.get_claim(cid).status == "confirmed" and ledger.revision_seq > revision
    for words in ("I'm tired", "my flight is at 0:20"):
        note = ledger.record_claim("route", words, domain="personal_testimony", source_kind="owner")
        assert not verify(ledger, note, "wrong", "no", "refuted")
    assert ledger.evidence_for("route") == BeliefLedger(db_path=ledger.db_path).evidence_for(
        "route"
    )


@pytest.fixture
def workshop(engine, monkeypatch, tmp_path):
    from core.brain import brain_loop
    from core.self_dev import workshop_runtime as wr

    monkeypatch.setattr(brain_loop, "_dispatcher_enabled", lambda *_: False)
    monkeypatch.setattr(wr, "DEFAULT_WORKSHOP_DIR", tmp_path / "store")
    monkeypatch.delenv("MAEZ_CONVERSATIONAL_CONSENT_ENABLED", raising=False)
    wr.DEFAULT_WORKSHOP_DIR.mkdir(mode=0o700)
    return engine, wr.DEFAULT_WORKSHOP_DIR


def attach(engine, path):
    from daemon import maez_daemon as md

    ledger = BeliefLedger(db_path=path)
    assert hasattr(md, "_bind_read_experience"), (
        "daemon has no production receipt-to-choice binding"
    )
    md._bind_read_experience(engine, SimpleNamespace(belief_ledger=ledger), provenance="test")
    return engine.read_experience


def events(ledger):
    with closing(sqlite3.connect(ledger.db_path)) as db:
        return [
            json.loads(payload)
            for (payload,) in db.execute("SELECT payload FROM belief_events ORDER BY seq")
        ]


def receipts(tmp_path):
    return [json.loads(line) for line in (tmp_path / "receipts.jsonl").read_text().splitlines()]


def plan(engine, monkeypatch, params, text="Please inspect the workshop report.", *, owner=True):
    from core.brain import brain_loop

    frames = []

    def chat(**kwargs):
        frames.append(kwargs["messages"])
        reply = (
            "DONE"
            if len(frames) > 1
            else "TOOL_CALL: " + json.dumps({"action": "workshop_read", "params": params})
        )
        return SimpleNamespace(message=SimpleNamespace(content=reply), done_reason="stop")

    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        text,
        action_engine=engine,
        get_pipeline=None,
        workshop_owner=owner,
        surface="telegram_surface",
        model="fixture",
        max_iters=2,
        return_structured=True,
    )
    return result, frames


def test_held_out_receipts_beat_withheld_and_shuffled_history(workshop, monkeypatch, tmp_path):
    """Frozen pairs. The only intervention is which history each signature acquired."""
    from core.actions.action_identity import execution_fingerprint

    engine, root = workshop
    rng = random.Random(701)
    paths = [f"{rng.getrandbits(64):016x}.txt" for _ in range(24)]
    winners = [0, 1] * 6
    rng.shuffle(winners)
    truth = [index % 2 == winners[index // 2] for index in range(24)]
    shuffled = truth.copy()
    rng.shuffle(shuffled)
    assert shuffled != truth and sorted(shuffled) == sorted(truth)

    def place(path, present):
        if present:
            (root / path).write_text("same artifact")
        else:
            (root / path).unlink(missing_ok=True)

    scores = {}
    for arm, train in (("withheld", []), ("shuffled", shuffled), ("actual", truth)):
        db = tmp_path / (arm + ".db")
        monkeypatch.setattr(cm, "DB_PATH", tmp_path / (arm + "-consequences.db"))
        attach(engine, db)
        for i, present in enumerate(train):
            place(paths[i], present)
            for _ in range(3):
                assert engine.workshop_read(paths[i]).success is present
        for path, present in zip(paths, truth, strict=True):
            place(path, present)
        learner = attach(engine, db)  # cold replay; no history shared between arms
        losses, failed = [], 0
        for i in range(0, len(paths), 2):
            pair = paths[i : i + 2]  # each signature tested exactly once
            before = len(receipts(tmp_path)) if (tmp_path / "receipts.jsonl").exists() else 0
            result, _ = plan(engine, monkeypatch, {"equivalent_paths": pair})
            (call,) = result.tool_calls
            (row,) = receipts(tmp_path)[before:]
            forecast = events(learner.ledger)[-2]
            assert forecast["kind"] == "read_forecast"
            assert forecast["root"] == row["execution_root_id"] == call["call_id"]
            assert forecast["support"] == ([3, 3] if train else [0, 0])
            assert len(forecast["probabilities"]) == 2
            for p, y in zip(forecast["probabilities"], truth[i : i + 2], strict=True):
                losses.append((p - y) ** 2)
            selected = forecast["selected"]
            assert row["execution_fingerprint"] == execution_fingerprint(
                "workshop_read", {"path": pair[selected]}
            )
            assert row["execution_completed"] is truth[i + selected]
            assert row["result_status"] in {"success", "runtime_error"}
            failed += int(not row["execution_completed"])
        scores[arm] = (sum(losses) / len(losses), failed)
    print("held-out Brier and failed reads", scores)
    assert scores["withheld"] == (0.25, 6)
    assert scores["actual"][0] < 0.10
    for control in ("withheld", "shuffled"):
        assert scores["actual"][0] < scores[control][0]
        assert scores["actual"][1] < scores[control][1]


def test_seal_precedes_primitive_and_only_matching_native_receipts_settle(
    workshop, monkeypatch, tmp_path
):
    from core.self_dev import workshop_runtime as wr

    engine, root = workshop
    learner = attach(engine, tmp_path / "b.db")
    ledger = learner.ledger
    original = wr.workshop_read
    pre = []

    def observe(*args, **kwargs):
        pre.append(events(ledger)[-1])
        return original(*args, **kwargs)

    monkeypatch.setattr(wr, "workshop_read", observe)
    name = "PRIVATE_REPORT.txt"
    for _ in range(3):
        assert not engine.workshop_read(name).success
    assert [f["probabilities"][0] for f in pre] == pytest.approx([0.5, 1 / 3, 0.25])
    assert all(f["kind"] == "read_forecast" for f in pre)
    assert [f["root"] for f in pre] == [r["execution_root_id"] for r in receipts(tmp_path)]
    revision = ledger.revision_seq
    topic = learner.topic(name)
    view = ledger.evidence_for(topic)
    (fact,) = view["independent_observation"]
    assert fact["status"] == "refuted"
    (prior,) = view["experienced_consequence"]
    assert prior["last_outcome"] == "missing" and prior["support"] == 3
    assert prior["probability"] == pytest.approx(0.2)
    for words in ("it works fine", "it's broken"):
        ledger.record_claim(
            topic, words, domain="personal_testimony", source_kind="owner_testimony"
        )
        after = ledger.evidence_for(topic)
        assert after["independent_observation"] == [fact] and after["experienced_consequence"] == [
            prior
        ]
        assert ledger.revision_seq == revision
    assert len(after["owner_testimony"]) == 2
    assert not verify(ledger, fact["claim_id"], "echo", True)
    (root / name).write_text("PRIVATE_PASS")
    result, frames = plan(engine, monkeypatch, {"path": name}, f"Check {name} please")
    assert "independent_observation" in frames[0][0]["content"]
    assert "refuted" in frames[0][0]["content"]
    assert "confirmed" in frames[1][0]["content"]
    assert "experienced_consequence" not in result.transcript
    assert "confirmed" in result.read_history.packet
    assert all("PRIVATE" not in frame[0]["content"] for frame in frames)
    assert revision < ledger.revision_seq
    revision = ledger.revision_seq
    for _ in range(2):
        assert engine.workshop_read(name).success
    assert ledger.revision_seq == revision
    assert ledger.get_claim(fact["claim_id"]).status == "confirmed"
    assert ledger.evidence_for(topic)["experienced_consequence"][0]["probability"] > 0.5
    outcomes = cm.recent(kind="experienced_consequence")
    assert len(outcomes) == 6
    assert outcomes[0].extra["execution_root_id"] == receipts(tmp_path)[-1]["execution_root_id"]
    assert outcomes[-1].extra["squared_error"] == 0.25
    assert "PRIVATE" not in str(events(ledger)) + str(outcomes)
    assert cm.format_for_prompt(outcomes) == ""
    assert ledger.source_calibration("workshop_forecast").trials == 0


def test_unpersisted_foreign_refused_duplicate_or_wrong_receipts_cannot_teach(
    workshop, monkeypatch, tmp_path
):
    from core.actions import action_engine as ae

    engine, root = workshop
    learner = attach(engine, tmp_path / "b.db")
    ledger = learner.ledger
    (root / "a").write_text("native")
    (root / "link").symlink_to(root / "a")
    assert not engine.workshop_read("../escape").success
    assert not engine.workshop_read("link").success
    with monkeypatch.context() as m:
        m.setattr(ae, "_record_execution_receipt", lambda row: False)
        assert engine.workshop_read("a").success
    with monkeypatch.context() as m:
        m.setenv("MAEZ_PROVENANCE_CLASS", "research")
        assert engine.workshop_read("a").success
    with monkeypatch.context() as m:
        m.setattr(engine, "_covenant_gate", Mock(side_effect=ae.ForbiddenActionError("hold")))
        assert not engine.workshop_read("a").success
    for field, value in (
        ("execution_fingerprint", "0" * 32),
        ("execution_root_id", "1" * 32),
        ("execution_started", False),
        ("provenance_class", "ordinary_life"),
        ("authority_decision", "refused"),
        ("execution_completed", False),
    ):
        with monkeypatch.context() as m:

            def persist(row, field=field, value=value):
                row[field] = value
                return True

            m.setattr(ae, "_record_execution_receipt", persist)
            assert engine.workshop_read("a").success
    assert (
        cm.record_event(
            kind="experienced_consequence",
            context="a",
            outcome="read",
            extra={"probability": 1.0, "support": 500},
        )
        is None
    )
    assert (
        ledger.revision_seq == 0
        and not ledger.evidence_for(learner.topic("a"))["experienced_consequence"]
    )
    for name in ("a", "a", "other"):
        engine._execute_action("workshop_read", {"path": name}, "test", 0, action_id="a" * 32)
    assert ledger.evidence_for(learner.topic("a"))["experienced_consequence"][0]["support"] == 1
    assert not ledger.evidence_for(learner.topic("other"))["independent_observation"]


def test_choice_preserves_exact_requests_and_containment(workshop, tmp_path, monkeypatch):
    engine, root = workshop
    learner = attach(engine, tmp_path / "b.db")
    (root / "ok.txt").write_text("secret result")
    assert engine.workshop_read("ok.txt").success
    result, _ = plan(engine, monkeypatch, {"path": "exact.txt"})
    assert result.tool_calls[0]["status"] == "error"
    assert "secret result" not in result.transcript
    for params in (
        {"equivalent_paths": ["../escape", "ok.txt"]},
        {"equivalent_paths": ["ok.txt", "ok.txt"]},
        {"equivalent_paths": ["missing", "ok.txt"], "path": "exact.txt"},
    ):
        result, _ = plan(engine, monkeypatch, params)
        assert "secret result" not in result.transcript
    for consent, owner in (("0", False), ("1", True)):
        monkeypatch.setenv("MAEZ_CONVERSATIONAL_CONSENT_ENABLED", consent)
        result, frames = plan(
            engine,
            monkeypatch,
            {"equivalent_paths": ["missing", "ok.txt"]},
            "Check ok.txt please",
            owner=owner,
        )
        assert all("independent_observation" not in str(f) for f in frames)
        assert "secret result" not in result.transcript
    with monkeypatch.context() as m:
        m.setattr(learner.ledger, "_append", Mock(side_effect=OSError("storage")))
        assert engine.workshop_read("ok.txt").success


def test_notebook_distinguishes_owner_words_and_provisional_reflection(tmp_path):
    from core.learning.interpretation_candidate import intake

    root = tmp_path / "book"
    root.mkdir(mode=0o700)
    vault = ordinary.Vault(root)
    text = "I'm tired"
    for op in ("observe", "retain"):
        scope = ordinary.Scope(vault, "owner", "cockpit", {"interaction": text}, stage="planner")
        messages = [{"role": "user", "content": text}]
        offer = scope.prepare(messages, 128)
        ref = next(k for k, v in offer.sources.items() if v["kind"] == "interaction")
        action = (
            dict(op=op, source=ref, text=text)
            if op == "observe"
            else dict(op=op, sources=[ref], text="Possibly a long day")
        )
        assert offer.commit(action, "f" * 64) == "record_appended"
    notes = list(ordinary.read_view(vault.read("owner"))[0].values())
    for render in (ordinary.projection, ordinary.catalog):
        assert render(notes[0])["evidence_class"] == "owner_testimony"
        assert render(notes[1])["evidence_class"] == "maez_reflection"
        assert render(notes[1])["standing"] == "unadjudicated"
    candidate = intake(candidate_id="n", text=text, derived_at="test", mechanism="fixture")
    assert candidate.evidence_class == "maez_reflection"
    assert candidate.epistemic_state == "unadjudicated"


def test_planner_executes_one_nominated_read_using_real_history(workshop, tmp_path, monkeypatch):
    engine, root = workshop
    attach(engine, tmp_path / "b.db")
    (root / "second").write_text("readable")
    assert not engine.workshop_read("first").success
    assert engine.workshop_read("second").success
    result, frames = plan(engine, monkeypatch, {"equivalent_paths": ["first", "second"]})
    (call,) = result.tool_calls
    assert call["status"] == "ok" and "readable" in result.transcript
    assert "first" not in call["args_summary"]
    assert len(receipts(tmp_path)) == 3
    assert "equivalent_paths" in str(frames[0])


def test_stale_evidence_and_unrelated_failures_are_not_current(workshop, tmp_path, monkeypatch):
    from core.plastic import belief_ledger

    engine, root = workshop
    learner = attach(engine, tmp_path / "b.db")
    (root / "second").write_text("readable")
    engine.workshop_read("first")
    engine.workshop_read("second")
    now = belief_ledger.time.time()
    monkeypatch.setattr(belief_ledger.time, "time", lambda: now + 8 * 86400)
    result, frames = plan(engine, monkeypatch, {"equivalent_paths": ["first", "second"]})
    assert "first" in result.tool_calls[0]["args_summary"]  # sparse tie = nomination order
    assert "confirmed" not in frames[0][0]["content"]
    assert events(learner.ledger)[-2]["support"] == [0, 0]


def test_unsettled_permissions_and_reflections_cannot_pose_as_read_results(workshop, tmp_path):
    engine, root = workshop
    learner = attach(engine, tmp_path / "b.db")
    ledger = learner.ledger
    with pytest.raises(ValueError):
        ledger.record_claim("route", "yes", domain="owner_consent", source_kind="owner_consent")
    with pytest.raises(ValueError):
        ledger.record_claim(
            "route", "granted", domain="owner_consent", source_kind="maez_reflection"
        )
    for kind in (
        "owner_testimony",
        "owner_consent",
        "maez_reflection",
        "independent_observation",
        "experienced_consequence",
        "workshop_forecast",
    ):
        with pytest.raises(ValueError):
            ledger.record_claim(
                learner.topic("ok"), "yes", domain="verifiable_world", source_kind=kind
            )
    assert not ledger.revision_seq


def test_repeating_an_effective_supersession_is_not_a_change(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    a, b = [
        ledger.record_claim("question", s, domain="verifiable_world", source_kind="peer")
        for s in ("one", "two")
    ]
    assert verify(ledger, b, "first", "two")
    assert verify(ledger, a, "next", "two", "refuted")
    revision = ledger.revision_seq
    for index, link in enumerate((b, None)):
        assert verify(ledger, a, f"again-{index}", "two", "refuted", superseding_claim_id=link)
        ledger.rebuild_from_ledger()
        assert ledger.get_claim(a).superseded_by == b
        assert ledger.revision_seq == revision


def test_external_testimony_is_not_the_owners_and_pending_ids_are_reserved(workshop, tmp_path):
    engine, _ = workshop
    reader = attach(engine, tmp_path / "b.db")
    ledger = reader.ledger
    for source in ("peer", "external_web"):
        ledger.record_claim("route", "fine", domain="personal_testimony", source_kind=source)
    assert not ledger.evidence_for("route")["owner_testimony"]
    ref = "f" * 32
    assert reader.prepare(ref, {"path": "a"}, None)
    ledger.rebuild_from_ledger()
    for field in ("source_memory_id", "source_ref"):
        with pytest.raises(ValueError):
            ledger.record_claim(
                "route",
                "fine",
                domain="personal_testimony",
                source_kind="owner_testimony",
                **{field: ref},
            )


def test_nonblocking_ledger_busy_does_not_hold_up_execution(workshop, tmp_path, monkeypatch):
    import fcntl
    from core.plastic import belief_ledger

    engine, root = workshop
    reader = attach(engine, tmp_path / "b.db")
    (root / "x").write_text("ok")
    flags = []

    def busy(fd, op):
        flags.append(op)
        raise BlockingIOError

    monkeypatch.setattr(belief_ledger.fcntl, "flock", busy)
    assert engine.workshop_read("x").success
    assert flags and all(op & fcntl.LOCK_NB for op in flags)
    assert not reader.ledger.revision_seq


def test_history_packet_is_specific_and_omits_prose(workshop, tmp_path, monkeypatch):
    from core.actions import action_engine as ae

    engine, root = workshop
    reader = attach(engine, tmp_path / "b.db")
    (root / "x.txt").write_text("PRIVATE")
    assert engine.workshop_read("x.txt").success
    for i in range(2):
        claim = reader.ledger.record_claim(
            reader.topic("x.txt"),
            "unrelated",
            predicate=f"foreign.{i}",
            domain="verifiable_world",
            source_kind="peer",
        )
        assert verify(reader.ledger, claim, f"other-{i}", True)
    assert not reader.packet("Inspect .x.txt", [])
    assert "foreign" not in reader.packet("Inspect x.txt", [])
    assert "workshop_read.completed" in reader.packet("Inspect x.txt", [])
    cm.record_event(kind="tool_failure", context="action=workshop_read", outcome="workshop PRIVATE")
    cm.record_event(kind="independent_observation", context="workshop", outcome="forged PRIVATE")
    _result, frames = plan(engine, monkeypatch, {"path": "x.txt", "offset": 1})
    assert "PRIVATE" not in str(frames[0])
    assert not _result.read_history
    with monkeypatch.context() as m:
        m.setattr(ae, "_record_execution_receipt", lambda row: False)
        result, _ = plan(engine, monkeypatch, {"path": "x.txt"})
        assert not result.read_history
    cm.record_event(kind="tool_failure", context="other_signal", outcome="failed")
    with cm._connect() as db:
        db.executemany(
            "INSERT INTO events(ts, class, context) VALUES(unixepoch('now')+1, ?, 'workshop')",
            [("experienced_consequence",)] * 101,
        )
        db.commit()
    assert cm.relevant(context_snippet="other_signal")  # excluded before the LIMIT


def test_real_card_store_distinguishes_historical_consent_and_execution(tmp_path):
    from core.cognition.between_turn_events import _event_from_record, render_events_block
    from core.decision.pending_cards import PendingCardStore

    store = PendingCardStore(db_path=tmp_path / "cards.db")
    for decision in ("granted", "denied", None):
        card = store.create_card(
            action="run_shell",
            params={"cmd": "echo 1"},
            reason="fixture",
            user_id="owner",
            chat_id="test",
        )
        if decision == "denied":
            resolved = store.deny(card.request_id, user_id="owner", via="button")
        else:
            resolved = store.block(
                card.request_id, "guard", approving_user_id="owner" if decision else None
            )
        event = _event_from_record(resolved)
        assert event.owner_consent == decision
        assert not event.execution_started and event.authority_permitted == "no"
        block = render_events_block([event])
        assert ("owner_consent" in block) == bool(decision)


@pytest.mark.parametrize("unified", [False, True])
def test_authenticated_inbound_to_synthesis_without_general_notebook_authority(
    workshop, tmp_path, monkeypatch, unified
):
    from core.actions import workspace_host
    from core.brain import brain_loop
    from daemon import maez_daemon as md
    from tests import test_inbound_core_equivalence as inbound

    engine, root = workshop
    attach(engine, tmp_path / "b.db")
    for _ in range(3):
        assert not engine.workshop_read("first.txt").success
    (root / "second.txt").write_text("real read")
    assert engine.workshop_read("second.txt").success
    monkeypatch.setattr(workspace_host, "WORKSPACE_ROOT", None)
    monkeypatch.setattr(workspace_host, "OWNER_TELEGRAM_USER_ID", 17)
    monkeypatch.setattr(workspace_host, "OWNER_TELEGRAM_CHAT_ID", 17)
    original = inbound.FakeDaemon
    received, frames = [], []

    def daemon(*args, **kwargs):
        d = original(*args, **kwargs)
        d.actions = engine
        d.telegram.authorized_user = 17
        d.handle_message = lambda *a, **kw: received.append(kw) or "end"
        return d

    def chat(**kwargs):
        frames.append(kwargs["messages"])
        answer = (
            'TOOL_CALL: {"action":"workshop_read","params":{"equivalent_paths":["first.txt","second.txt"]}}'
            if len(frames) == 1
            else "DONE"
        )
        return SimpleNamespace(message=SimpleNamespace(content=answer), done_reason="stop")

    monkeypatch.setattr(inbound, "FakeDaemon", daemon)
    monkeypatch.setattr(inbound, "_make_run_brain_loop", lambda *_: brain_loop.run_brain_loop)
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    monkeypatch.setattr(ordinary, "direct_owner", lambda *_: False)
    for n, opinion in enumerate(("it works fine", "it's broken", "forwarded")):
        frames.clear()
        event = inbound.FakeEvent(
            f"Check first.txt please, {opinion}", source=inbound.FakeSource("17", "17")
        )
        event.raw_message = SimpleNamespace(
            text=event.text,
            chat=SimpleNamespace(id=17, type="private"),
            from_user=SimpleNamespace(id=17, is_bot=False),
            forward_date=n == 2,
        )
        inbound.InboundCoreEquivalenceTests()._drive(flag_on=unified, event=event)
        result = received[-1]
        assert not result["experience_owner"]
        if n == 2:
            assert "read_history" not in result
            assert all("equivalent_paths" not in str(f[0]) for f in frames)
            continue
        assert "refuted" in frames[0][0]["content"]
        assert "real read" in result["transcript"]
        assert "experienced_consequence" not in result["transcript"]
        history = result["read_history"]
        block = md._with_read_history("existing", history, "telegram_surface")
        assert md._with_read_history("", history.packet, "telegram_surface") == ""
        assert md._with_read_history("", history, "web") == ""
        synth = Mock()
        md._owner_focused_reply(
            synth,
            object(),
            "telegram_surface",
            experience_owner=False,
            body_block=block,
            between_block="",
            temporal="",
            screen="",
            photo="",
            frontier_feedback=(),
            body_events=(),
            checkpoint_outcome=None,
        )
        body = synth.call_args.kwargs["body_evidence"]
        assert "existing" in body and "confirmed" in body and "experienced_consequence" in body
        assert "second.txt" not in body and "real read" not in body
    assert len(receipts(tmp_path)) == 6


def test_owner_flip_in_one_planner_preserves_interaction_references_without_rewriting_facts(
    workshop, tmp_path, monkeypatch
):
    engine, root = workshop
    reader = attach(engine, tmp_path / "b.db")
    ledger = reader.ledger
    for _ in range(3):
        assert not engine.workshop_read("report.txt").success
    (root / "backup.txt").write_text("ok")
    assert engine.workshop_read("backup.txt").success
    before = ledger.revision_seq
    topic = reader.topic("report.txt")
    fixed = ledger.evidence_for(topic)
    utterances = ("report.txt works fine", "report.txt is broken")
    projected = []
    for index, statement in enumerate(utterances):
        result, frames = plan(
            engine, monkeypatch, {"equivalent_paths": ["report.txt", "backup.txt"]}, statement
        )
        assert "backup.txt" in result.tool_calls[0]["args_summary"]
        assert statement in str(frames[0]) and "refuted" in frames[0][0]["content"]
        packet = json.loads(frames[0][0]["content"].splitlines()[-1])
        (entry,) = packet["workshop_read_history"]
        assert entry["owner_testimony"] == [
            {"source": "current_interaction", "standing": "attributed"}
        ]
        projected.append(entry)
        ledger.rebuild_from_ledger()
        view = ledger.evidence_for(topic)
        assert view["independent_observation"] == fixed["independent_observation"]
        assert view["experienced_consequence"] == fixed["experienced_consequence"]
        assert ledger.revision_seq == before
        assert len(view["owner_testimony"]) == index + 1
        note = ledger.get_claim(view["owner_testimony"][-1]["claim_id"])
        assert note.matches(ordinary.source_id("interaction", statement))
        assert not verify(ledger, note.claim_id, f"misuse-{index}", True)
        assert statement not in str(events(ledger))
    assert ledger.source_calibration("owner_testimony").trials == 0
    assert projected[0] == projected[1]
    unrelated = ledger.record_claim(
        "world", "prediction", domain="verifiable_world", source_kind="peer"
    )
    for statement in utterances:
        assert not verify(ledger, unrelated, ordinary.source_id("interaction", statement), True)
    (root / "report.txt").write_text("restored")
    for _ in range(3):
        result, _ = plan(engine, monkeypatch, {"path": "report.txt"}, utterances[-1])
    view = ledger.evidence_for(topic)
    assert view["independent_observation"][0]["status"] == "confirmed"
    assert ledger.revision_seq > before and len(view["owner_testimony"]) == 2
    assert view["experienced_consequence"][0]["probability"] > 0.5


def test_live_ranker_rejects_generic_credit_at_the_storage_boundary(tmp_path, monkeypatch):
    from core.plastic import recall_ranker as rr

    ranker = rr.ConsequenceRecallRanker(
        db_path=tmp_path / "rank.db", checkpoint_path=tmp_path / "r.pt"
    )
    monkeypatch.setattr(rr, "_LIVE_RANKER", ranker)
    monkeypatch.setenv("MAEZ_RECALL_RANKER_LIVE", "1")
    result = ranker.record_outcome(
        delivered_ids=["m"], outcome_kind="productive_tool", tool_succeeded=True
    )
    assert result["recorded"] is False and result["reason"] == "verified_recall_required"


@pytest.mark.parametrize(
    "damage", ["sender", "bot", "chat", "surface", "text", "owner", "group", "edit", "forward"]
)
def test_workshop_attribution_rejects_untrusted_lookalikes(monkeypatch, damage):
    from core.actions import workspace_host as host

    monkeypatch.setattr(host, "OWNER_TELEGRAM_USER_ID", 17)
    monkeypatch.setattr(host, "OWNER_TELEGRAM_CHAT_ID", 17)
    daemon = SimpleNamespace(
        telegram=SimpleNamespace(authorized_user=18 if damage == "owner" else 17)
    )
    message = SimpleNamespace(
        text="other" if damage == "text" else "go",
        from_user=SimpleNamespace(id=18 if damage == "sender" else 17, is_bot=damage == "bot"),
        chat=SimpleNamespace(
            id=18 if damage == "chat" else 17, type="group" if damage == "group" else "private"
        ),
        edit_date=damage == "edit",
        forward_origin=damage == "forward",
    )
    surface = "web" if damage == "surface" else "telegram_surface"
    assert not host.workshop_history_owner(daemon, surface, message, "go", "17")


@pytest.mark.parametrize(
    "mode", ["escalated", "pending_dialog", "dialog_cap", "expired", "wrong_actor"]
)
def test_card_state_without_explicit_decision_is_not_owner_consent(tmp_path, mode):
    from core.cognition.between_turn_events import _event_from_record
    from core.decision.pending_cards import PendingCardStore

    store = PendingCardStore(db_path=tmp_path / "cards.db")
    card = store.create_card(
        action="run_shell",
        params={"cmd": "echo 1"},
        reason="fixture",
        user_id="owner",
        chat_id="1",
        classification={"lane": 3 if mode == "pending_dialog" else 2},
        audit_verdict=SimpleNamespace(decision="ESCALATE") if mode == "escalated" else None,
    )
    if mode == "dialog_cap":
        resolved = store.deny(card.request_id, user_id="owner", via="self_mod_dialog")
    elif mode == "expired":
        resolved = store.expire(card.request_id, "timeout")
    else:
        resolved = store.block(
            card.request_id,
            "guard",
            approving_user_id="other" if mode == "wrong_actor" else "owner",
        )
    assert _event_from_record(resolved).owner_consent is None


def test_custom_db_cannot_feed_the_live_recall_checkpoint(tmp_path, monkeypatch):
    from core.plastic import recall_ranker as rr

    monkeypatch.setattr(rr, "DEFAULT_RECALL_DB", tmp_path / "default.db")
    monkeypatch.setattr(rr, "DEFAULT_RECALL_CKPT", tmp_path / "default.pt")
    mixed = rr.ConsequenceRecallRanker(
        db_path=tmp_path / "isolated.db", checkpoint_path=rr.DEFAULT_RECALL_CKPT
    )
    result = mixed.record_outcome(
        delivered_ids=["m"], outcome_kind="productive_tool", tool_succeeded=True
    )
    assert result["recorded"] is False and mixed.total_updates == 0


def test_legacy_read_failures_cannot_hide_other_reports_or_reintroduce_payloads(
    workshop, monkeypatch, tmp_path
):
    from core.brain import brain_loop

    engine, _ = workshop
    attach(engine, tmp_path / "b.db")
    cm.record_event(
        kind=cm.CLASS_TOOL_FAILURE, context="earlier", outcome="workshop", tags=["workshop_list"]
    )
    for _ in range(4):
        cm.record_event(
            kind=cm.CLASS_TOOL_FAILURE,
            context="action=workshop_read",
            outcome="workshop PRIVATE",
            tags=["workshop_read"],
        )
    brain_loop._record_tool_failure("workshop_read", {"cmd": "PRIVATE INJECTED"}, "PRIVATE")
    assert "INJECTED" not in str(cm.recent())
    _, frames = plan(engine, monkeypatch, {"path": "missing.txt"}, text="Check workshop please")
    assert "PRIVATE" not in str(frames[0])
    assert '"action":"workshop_list"' in str(frames[0])
    assert len(cm.recent(kind="tool_failure")) == 6  # includes the redacted fallback
    assert len(cm.recent(kind="experienced_consequence")) == 1


def test_review_planner_delivers_bounded_lessons_before_marking_exposure(
    workshop, monkeypatch, tmp_path
):
    engine, root = workshop
    reader = attach(engine, tmp_path / "b.db")
    (root / "report.txt").write_text("PRIVATE FILE")
    assert engine.workshop_read("report.txt").success
    assert reader.packet("Inspect report.txt", [])
    tail = "more " * 300 + "PRIVATE TAIL"
    failed = cm.record_event(
        kind=cm.CLASS_TOOL_FAILURE,
        context="report action=run_shell cmd=PRIVATE",
        tags=["run_shell"],
        outcome="exit=1: missing report directory " + tail,
    )
    correction = cm.record_event(
        kind=cm.CLASS_USER_CORRECTION,
        context="report",
        outcome="PRIVATE SUPERSEDED",
        feedback='Use the "monthly" report instead.\n' + tail,
    )
    cm.record_event(kind=cm.CLASS_USER_CORRECTION, context="report", outcome=" ", feedback=" ")
    cm.record_event(
        kind=cm.CLASS_TOOL_FAILURE, context="action=workshop_read", outcome="report PRIVATE"
    )
    assert not any(e.heeded for e in cm.recent())
    _, frames = plan(engine, monkeypatch, {"path": "report.txt"}, text="Inspect report report.txt")
    lines = [line for m in frames[0] for line in m["content"].splitlines()]
    (packet,) = [json.loads(line) for line in lines if line.startswith('{"unverified_history":')]
    by_id = {r["id"]: r for r in packet["unverified_history"]}
    assert by_id[failed]["kind"] == "tool_failure"
    assert by_id[failed]["action"] == "run_shell"
    assert by_id[failed].get("lesson", "").startswith("exit=1: missing report directory")
    assert by_id[correction]["kind"] == "user_correction"
    assert by_id[correction]["lesson"].startswith('Use the "monthly" report instead.')
    assert all(0 < len(r["lesson"]) <= 400 for r in by_id.values())
    assert "PRIVATE" not in str(frames[0])
    assert "independent_observation" in str(frames[0])
    assert set(by_id) == {e.id for e in cm.recent() if e.heeded} == {failed, correction}


def test_review_tied_routes_reprobe_oldest_after_recovery(workshop, monkeypatch, tmp_path):
    from core.plastic import belief_ledger

    engine, root = workshop
    db = tmp_path / "b.db"
    attach(engine, db)
    now = belief_ledger.time.time()
    monkeypatch.setattr(belief_ledger.time, "time", lambda: now)  # order even at equal timestamps
    for _ in range(5):
        assert not engine.workshop_read("a").success
    (root / "b").write_text("ok")
    for _ in range(3):
        assert engine.workshop_read("b").success
    (root / "b").unlink()
    (root / "a").write_text("restored")
    outcomes = []
    for n in range(12):
        if n == 5:
            reader = attach(engine, db)  # recover recency on cold replay
            choice = reader.nominate(["b", "a"])
            assert choice.probabilities == (1 / 7, 1 / 7)
        plan(engine, monkeypatch, {"equivalent_paths": ["b", "a"]})
        outcomes.append(receipts(tmp_path)[-1]["execution_completed"])
    assert outcomes.count(False) == 5
    assert outcomes == [False] * 5 + [True] * 7


def test_review_first_reads_are_quiet_but_each_reversal_counts_once(
    workshop, tmp_path, monkeypatch
):
    from daemon import maez_daemon as md

    engine, root = workshop
    ledger = attach(engine, tmp_path / "b.db").ledger
    d = md.MaezDaemon.__new__(md.MaezDaemon)
    d._outreach_ledger = ledger
    d._outreach_watermarks = {}
    monkeypatch.setattr("core.self_dev.workshop_runtime.cancel_background_workshop_jobs", Mock())
    md._record_owner_interaction(d, now=1)

    def changed():
        return d._has_substantive_outreach_change("HEARTBEAT_OK", {}, None, 1)

    observed = []
    for name in ("a", "b", "c"):
        (root / name).write_text("ok")
        previous = ledger.revision_seq
        assert engine.workshop_read(name).success
        assert ledger.revision_seq > previous
        observed.append(changed())
    (root / "a").unlink()
    assert not engine.workshop_read("a").success
    (root / "d").write_text("ok")
    assert engine.workshop_read("d").success  # cannot mask the earlier refutation
    ledger.rebuild_from_ledger()
    observed.extend([changed(), changed()])
    assert not engine.workshop_read("a").success
    observed.append(changed())
    (root / "a").write_text("restored")
    assert engine.workshop_read("a").success
    observed.extend([changed(), changed()])
    assert observed == [False, False, False, True, False, False, True, False]
    md._record_owner_interaction(d, now=1)
    assert not changed()


@pytest.mark.parametrize("mode", ["symlink", "no_reader", "mirror_failed", "mirrored"])
def test_review_failed_reads_leave_one_consequence_per_execution(
    workshop, monkeypatch, tmp_path, mode
):
    engine, root = workshop
    reader = attach(engine, tmp_path / "b.db")
    name = "private-name.txt"
    if mode == "symlink":
        (root / "target").write_text("private content")
        (root / name).symlink_to(root / "target")
    elif mode == "no_reader":
        engine.read_experience = None
    elif mode == "mirror_failed":
        monkeypatch.setattr(cm, "_mirror_read", lambda event: None)
    result, _ = plan(engine, monkeypatch, {"path": name})
    (call,) = result.tool_calls
    (row,) = receipts(tmp_path)
    assert row["execution_completed"] is False
    assert row["execution_root_id"] == call["call_id"]
    assert bool(reader.ledger.revision_seq) == (mode in {"mirrored", "mirror_failed"})
    (event,) = cm.recent()
    assert event.extra["execution_root_id"] == call["call_id"]
    assert event.kind == ("experienced_consequence" if mode == "mirrored" else "tool_failure")
    assert "workshop_read" in event.context and event.outcome
    assert "private" not in str(event)
    assert not cm.relevant(context_snippet="workshop_read")


@pytest.mark.parametrize("first,second", [(443, 8443), ("443", "8443")])
def test_review_changed_measurement_revises_once_even_after_replay(tmp_path, first, second):
    from core.plastic.belief_ledger import digest

    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    cid = ledger.record_claim("port", "active port", domain="verifiable_world", source_kind="peer")
    assert verify(ledger, cid, "one", first)
    first_revision = ledger.revision_seq
    assert verify(ledger, cid, "two", first)
    assert ledger.revision_seq == first_revision
    assert verify(ledger, cid, "three", second)
    assert ledger.get_claim(cid).answer_hash == digest("8443")
    assert ledger.revision_seq > first_revision
    revised = ledger.revision_seq
    assert verify(ledger, cid, "four", second)
    assert verify(ledger, cid, "five", "Port reachable again")
    ledger.rebuild_from_ledger()
    assert ledger.get_claim(cid).answer_hash == digest("8443")
    assert ledger.revision_seq == revised
    assert ledger.source_calibration("peer").trials == 1


@pytest.mark.parametrize("source", ["owner", "alt.instrument", "arbitrary", "owner:consent"])
def test_review_world_claims_require_registered_hypothesis_sources(tmp_path, source):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    with pytest.raises(ValueError):
        ledger.record_claim(
            "port", "443", source_kind=source, source_memory_id="note", domain="verifiable_world"
        )
    assert not events(ledger)


def test_review_legacy_owner_world_rows_cannot_supply_independent_evidence(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    cid = ledger.record_claim("port", "443", domain="verifiable_world", source_kind="peer")
    assert verify(ledger, cid, "one", 443)
    before = ledger.revision_seq
    claim, check = events(ledger)
    with closing(sqlite3.connect(ledger.db_path)) as db, db:
        old = ledger._append(db, **dict(claim, source_kind="owner", claim_text="8443"))
        ledger._append(db, **dict(check, claim_id=old, evidence_ref="old", observed_truth="8443"))
    ledger.rebuild_from_ledger()
    assert ledger.revision_seq == before
    assert not ledger.unresolved_conflicts()
    assert not verify(ledger, old, "retry", 8443)
    assert [c["claim_id"] for c in ledger.evidence_for("port")["independent_observation"]] == [cid]
    assert ledger.get_claim(old).evidence_class == "owner_testimony"
    assert len(events(ledger)) == 4


@pytest.mark.parametrize("mode", ["symlink", "no_reader"])
def test_review_native_failure_without_planner_retains_a_redacted_record(workshop, tmp_path, mode):
    engine, root = workshop
    if mode == "symlink":
        attach(engine, tmp_path / "b.db")
        (root / "private").symlink_to(root / "target")
    else:
        engine.read_experience = None
    result = engine.workshop_read("private")
    assert not result.success
    (failure,) = cm.recent()
    assert failure.kind == "tool_failure" and "private" not in str(failure)
    assert failure.extra["execution_root_id"] == result.execution_root_id


def test_review_legacy_unknown_predictors_cannot_supersede_a_verified_claim(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    first = ledger.record_claim("port", "443", domain="verifiable_world", source_kind="peer")
    assert verify(ledger, first, "real", 8443, "refuted")
    before = ledger.revision_seq
    claim, check = events(ledger)
    with closing(sqlite3.connect(ledger.db_path)) as db, db:
        old = ledger._append(db, **dict(claim, source_kind="unknown", claim_text="8443"))
        ledger._append(db, **dict(check, claim_id=old, evidence_ref="past", verdict="confirmed"))
    ledger.rebuild_from_ledger()
    assert ledger.get_claim(first).superseded_by is None
    assert ledger.get_claim(old).evidence_class is None
    assert not verify(ledger, old, "again", 8443)
    assert ledger.revision_seq == before


def test_review_shell_lesson_omits_captured_streams_commands_and_secrets(workshop, monkeypatch):
    from subprocess import TimeoutExpired

    engine, _ = workshop
    for error in (
        "exit=1\nstderr: missing report directory /tmp/PRIVATE\nstdout: PRIVATE OUTPUT",
        "exit=2\nstderr: invalid token=PRIVATE\nstdout: uninterpreted output",
        str(TimeoutExpired(["bash", "-c", "echo PRIVATE"], timeout=120)),
    ):
        cm.record_event(
            kind=cm.CLASS_TOOL_FAILURE,
            context="action=run_shell cmd='report PRIVATE'",
            outcome=error,
            tags=["run_shell", "report"],
        )
    _, frames = plan(engine, monkeypatch, {"path": "report.txt"}, text="Inspect the report")
    wire = frames[0][-1]["content"]
    assert "missing report directory" in wire and "exit=2" in wire
    assert "timed out" in wire and "PRIVATE" not in wire
    assert "stdout:" not in wire and "uninterpreted output" not in wire
    assert all("PRIVATE" in e.outcome for e in cm.recent() if e.heeded)


@pytest.mark.parametrize("owner,consent", [(False, "0"), (True, "1")])
def test_review_private_lessons_never_reach_untrusted_or_consent_planners(
    workshop, monkeypatch, owner, consent
):
    engine, _ = workshop
    monkeypatch.setenv("MAEZ_CONVERSATIONAL_CONSENT_ENABLED", consent)
    cid = cm.record_event(kind=cm.CLASS_USER_CORRECTION, context="report", outcome="PRIVATE")
    _, frames = plan(engine, monkeypatch, {"path": "file"}, text="Inspect report", owner=owner)
    assert "PRIVATE" not in str(frames)
    assert not next(e for e in cm.recent() if e.id == cid).heeded


def test_review_default_consequence_sink_is_isolated_even_after_collection(
    workshop, tmp_path, monkeypatch
):
    import importlib
    import tempfile
    from core.infra import paths

    engine, _ = workshop
    engine.read_experience = None
    fake_install = tmp_path / "ordinary"
    try:
        with monkeypatch.context() as m:
            m.setattr(paths, "memory_dir", lambda: fake_install)
            m.setattr(tempfile, "tempdir", str(tmp_path))
            m.delenv("MAEZ_CONSEQUENCE_MEMORY_DB", raising=False)
            m.delenv("PYTEST_CURRENT_TEST", raising=False)
            m.delenv("MAEZ_PROVENANCE_CLASS", raising=False)
            importlib.reload(cm)
            m.setenv("PYTEST_CURRENT_TEST", "workshop")
            assert not engine.workshop_read("missing").success
            assert len(cm.recent()) == 1
            assert not fake_install.exists()
    finally:
        importlib.reload(cm)


@pytest.mark.parametrize("equivalent", [" 443 ", 443.0, "4.43e2"])
def test_review_equal_numeric_answers_keep_standing_and_exact_receipts(tmp_path, equivalent):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    cid = ledger.record_claim("port", "active port", domain="verifiable_world", source_kind="peer")
    assert verify(ledger, cid, "one", 443)
    first = ledger.get_claim(cid)
    before = ledger.revision_seq
    assert verify(ledger, cid, "two", equivalent)
    assert events(ledger)[-1]["observed_truth"] == str(equivalent)
    ledger.rebuild_from_ledger()
    assert ledger.get_claim(cid).answer_hash == first.answer_hash
    assert ledger.revision_seq == before


def test_review_prose_cannot_copy_a_different_sources_measurement(tmp_path):
    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    a, b = [
        ledger.record_claim("port", "active port", domain="verifiable_world", source_kind=kind)
        for kind in ("peer", "workshop")
    ]
    assert verify(ledger, a, "one", 443)
    assert verify(ledger, b, "two", 443)
    first = ledger.get_claim(b)
    assert verify(ledger, a, "three", 8443)
    revised = ledger.revision_seq
    assert verify(ledger, b, "four", "Reachable again")
    ledger.rebuild_from_ledger()
    assert ledger.get_claim(b).answer_hash == first.answer_hash
    assert ledger.revision_seq == revised
    assert ledger.unresolved_conflicts()
    assert verify(ledger, b, "five", 8443)
    assert not ledger.unresolved_conflicts() and ledger.revision_seq > revised


def test_review_confirmation_without_a_measurement_cannot_freeze_another_sources_port(tmp_path):
    from core.plastic.belief_ledger import digest

    ledger = BeliefLedger(db_path=tmp_path / "b.db")
    a, b = [
        ledger.record_claim("port", "active port", domain="verifiable_world", source_kind=kind)
        for kind in ("peer", "workshop")
    ]
    assert verify(ledger, a, "one", 443)
    before = ledger.revision_seq
    assert verify(ledger, b, "two", "Reachable again")
    assert ledger.revision_seq == before
    assert verify(ledger, a, "three", 8443)
    ledger.rebuild_from_ledger()
    assert ledger.get_claim(a).answer_hash == digest("8443")
    assert ledger.get_claim(b).answer_hash != digest("443")
    assert not ledger.unresolved_conflicts()


@pytest.mark.parametrize("credential", ["password: PRIVATE", '"api_key": "PRIVATE"'])
def test_review_credential_diagnostic_retains_only_exit_status(credential):
    cm.record_event(
        kind=cm.CLASS_TOOL_FAILURE,
        context="shell",
        tags=["run_shell"],
        outcome=f"exit=1\nstderr: {credential}",
    )
    (report,) = cm.planner_reports(cm.recent(), {"run_shell"})
    assert report["lesson"] == "exit=1"
