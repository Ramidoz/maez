"""Offline Move 4 witnesses. Exercise real admission, storage and settlement paths."""
from copy import deepcopy
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.cognition import organic_rhythm as rhythm
from core.cognition.perception_signature import extract_axes
from core.evolution import drive_driven_curiosity as drive, dream_state, wonderings
from core.evolution.subjective_duration import SubjectiveDuration
from core.evolution.temperament import Temperament
from core.plastic import belief_ledger
from tests.curiosity_outcome_fixture import inquiry as _inquiry
from tests.test_move3_agency import body as body, live8 as live8, wake as wake
from tests.test_two_shelf_sleep_consolidation import _build_mm, _raw_row


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    from core.memory import memory_scoring
    from memory import memory_manager as mm

    monkeypatch.setattr(mm, "SOUL_PATH", tmp_path / "soul.md")
    monkeypatch.setattr(memory_scoring, "_DB_PATH", tmp_path / "scores.db")
    monkeypatch.delenv("MAEZ_METABOLIC_MEMORY", raising=False)
    for key in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("MAEZ_SUBJECTIVE_DURATION_LOG", str(tmp_path / "duration.jsonl"))
    for key in ("MAEZ_DREAM_LEGACY_AFK", "MAEZ_DREAM_SYNTHESIS_ENABLED",
                "MAEZ_DREAM_TELEGRAM_TICKETS", "MAEZ_LEGACY_CLOCK_SCHEDULES"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def dreaming(body, monkeypatch, tmp_path):
    d, _, chat = body
    ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "beliefs.db")
    monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: ledger)
    d.dream = dream_state.DreamState(d.memory, None, None, str(tmp_path / "dream.db"))
    d.dream.maybe_propose_training = Mock(return_value=None)
    d._dream_worker = Mock()
    d._dream_worker.submit.side_effect = lambda work: work() or True
    d._last_owner_interaction_ts = time.time() - 600
    d._regulation_organ.presence_vitals.return_value["consolidation_pressure"] = 0.0
    d.memory.recent_raw.return_value = {"documents": ["record"] * 12}
    return d, ledger, chat


def test_idle_alone_cannot_create_work_and_legacy_requires_opt_in(dreaming, monkeypatch):
    d, _, chat = dreaming
    d._last_owner_interaction_ts = time.time() - 24 * 3600
    monkeypatch.setenv("MAEZ_DREAM_LEGACY_AFK", "0")
    d._loop()
    d._dream_worker.submit.assert_not_called()
    monkeypatch.setenv("MAEZ_DREAM_LEGACY_AFK", "1")
    d.stop += 2
    d._loop()
    d.memory.recent_raw.assert_called_once()
    chat.assert_not_called()


@pytest.mark.parametrize("source", ["conflict", "debt"])
def test_fresh_debt_opens_once_before_30_minutes_even_with_synthesis_parked(dreaming, source):
    d, ledger, chat = dreaming
    vitals = d._regulation_organ.presence_vitals.return_value
    if source == "debt":
        vitals["consolidation_pressure"] = 0.92
    else:
        for answer in ("low", "high"):
            ledger.record_claim("tide", answer, domain="verifiable_world", source_kind="maez_self")
        assert ledger.unresolved_conflicts()
    d._loop()
    d.memory.recent_raw.assert_called_once()
    d.dream._last_dream_at -= 7200
    d.stop += 2
    d._loop()
    d.memory.recent_raw.assert_called_once()
    chat.assert_not_called()


@pytest.mark.parametrize("blocked", ["active", "foreground", "hot", "exhausted", "stale", "busy"])
def test_real_pressure_never_overrides_safety(dreaming, blocked, monkeypatch):
    from core.routing import brain_gateway

    d, _, chat = dreaming
    d._last_owner_interaction_ts = time.time() - 7200
    vitals = d._regulation_organ.presence_vitals.return_value
    vitals["consolidation_pressure"] = 0.95
    if blocked == "active":
        d._rohit_active_until = time.time() + 120
    elif blocked == "foreground":
        monkeypatch.setattr(brain_gateway.GATEWAY, "_in_flight",
                            SimpleNamespace(priority=brain_gateway.priority_of("owner_reply")))
    elif blocked == "hot":
        vitals["gpu_temp_c"] = 94
    elif blocked == "exhausted":
        vitals["gpu_headroom_c"] = 0
    elif blocked == "stale":
        vitals.update(gpu_temp_c=None, gpu_headroom_c=None)
    else:
        vitals["strain"] = 0.99
    d._loop()
    d._dream_worker.submit.assert_not_called()
    chat.assert_not_called()


def test_owner_arriving_after_submit_keeps_pressure_available(dreaming):
    d, _, chat = dreaming
    d._last_owner_interaction_ts = time.time() - 7200
    d._regulation_organ.presence_vitals.return_value["consolidation_pressure"] = 0.9

    def interrupt(work):
        d._last_owner_interaction_ts = time.time()
        work()
        return True

    d._dream_worker.submit.side_effect = interrupt
    d._loop()
    d._dream_worker.submit.assert_called_once()
    d.memory.recent_raw.assert_not_called()
    chat.assert_not_called()


def test_dream_is_a_candidate_and_preserves_its_parents(dreaming, monkeypatch):
    from core.memory import root_ancestry

    d, _, chat = dreaming
    captured = []
    monkeypatch.setattr(root_ancestry, "record", captured.append)
    monkeypatch.setattr(root_ancestry, "read_all", lambda: [])
    monkeypatch.setattr(d.dream, "_is_novel", lambda _: True)
    monkeypatch.setenv("MAEZ_DREAM_SYNTHESIS_ENABLED", "1")
    rows = d.memory.recent_raw.return_value
    rows.update(ids=[f"source-{i}" for i in range(12)],
                metadatas=[{"type": "telegram_exchange", "trust_tier": "lived"}] * 12)
    before = deepcopy(rows)
    proposal = "I notice the tide readings reverse at noon. Could a second gauge test the pattern?"
    chat.return_value = SimpleNamespace(message=SimpleNamespace(content=proposal))
    assert d.dream.run_dream_cycle(force=True) == proposal
    assert rows == before
    assert captured[0].parent_ids == tuple(rows["ids"])
    assert captured[0].epistemic_type == dict(
        type="dream_proposal", provenance_source="introspection", trust_tier="candidate"
    )
    d.memory.store_raw.assert_not_called()


def test_no_reward_for_fluff_or_penalty_for_silence(tmp_path):
    r = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    before = r.threshold, r.backlog_scale, r.effective_cooldown_s()
    assert not r.record_consolidation_result(raw_count=200, produced_summary=True, summary_chars=200)
    assert not r.record_consolidation_result(raw_count=20, produced_summary=False, summary_chars=0,
                                             is_quiet_stub=True)
    assert not r.record_consolidation_result(raw_count=20, produced_summary=False, summary_chars=0)
    assert (r.threshold, r.backlog_scale, r.effective_cooldown_s()) == before
    assert r.consolidations_run == 3 and r.consolidations_fruitful == 0


@pytest.mark.parametrize("answer", ["confirmed", "refuted"])
def test_committed_short_link_then_later_independent_forecast_score(tmp_path, monkeypatch, answer):
    from daemon.maez_daemon import MaezDaemon
    from memory import memory_manager as mm

    db = belief_ledger.BeliefLedger(db_path=tmp_path / "beliefs.db")
    cid = db.record_claim("port", "open", domain="verifiable_world", source_kind="workshop",
                          source_memory_id="raw-0", prior_confidence=0.8)
    d = object.__new__(MaezDaemon)
    d._outreach_ledger = db
    d.memory = _build_mm([_raw_row(f"raw-{i}", "open" if i == 0 else f"control-{i}", trust_tier="self_observed")
                          for i in range(12)], tmp_dir=tmp_path)
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: "open")
    d.memory.migrate_wings = Mock(return_value=0)
    r = d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    t0 = r.threshold
    assert d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False) == "open"
    assert r.consolidations_fruitful == 1
    assert r.threshold == t0
    assert r.record_consolidation_outcome(db) == 0
    assert db.record_verification(cid, verdict=answer, verifier_kind="tool_execution",
                                  evidence_ref="later distinct receipt")
    r = rhythm.OrganicRhythm(r.state_path)
    assert r.record_consolidation_outcome(db) == 1
    assert (r.threshold < t0) if answer == "confirmed" else (r.threshold > t0)
    assert rhythm.OrganicRhythm(r.state_path).record_consolidation_outcome(db) == 0


def test_nothing_is_quiet_and_never_stored_as_a_fact(tmp_path, monkeypatch):
    from memory import memory_manager as mm

    store = _build_mm([_raw_row(f"row-{i}", "data") for i in range(12)], tmp_dir=tmp_path)
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: "NOTHING")
    assert store.consolidate_daily(allow_expand_48h=False) is None
    assert store._last_consolidation_skip_reason == "nothing"
    assert not store.daily.add_calls
    assert store.raw.count() == 12


@pytest.fixture
def investigating(body, tmp_path, monkeypatch):
    from daemon import wondering_cycle

    d, db, chat = body
    monkeypatch.setattr(wondering_cycle, "advance_one", d.worker)
    monkeypatch.setattr(wondering_cycle, "ambient_prompt_block", lambda: "")
    monkeypatch.setenv("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED", "1")
    db.test_ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "outcomes.db")
    monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: db.test_ledger)
    d.temperament = Temperament(tmp_path / "temperament.db")
    d._curiosity = SimpleNamespace(store=db, current=lambda: True, born_at=1.0, bond_id="current-bond",
                                   duration=SubjectiveDuration(db_path=tmp_path / "duration.db"))
    return d, db, chat


@pytest.mark.parametrize("result", ["productive", "spent"])
def test_equivalent_biographies_diverge_through_real_terminal_worker(investigating, result):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    chat.return_value.message.content = "RESOLVED: done" if result == "productive" else "ABANDON: done"
    for i in range(3):
        _inquiry(db, result, root=f"run-{i}")
    d.stop = 3
    d._loop()
    cold = Temperament(d.temperament.db_path)
    history = cold.history("curiosity")[::-1]
    assert len(history) == 4
    for a, b in zip(history, history[1:], strict=False):
        assert b["prior_value"] == a["value"]
        assert (b["value"] > a["value"]) if result == "productive" else (b["value"] < a["value"])
    expected = [4.0, 4.5, 5.0, 5.5] if result == "productive" else [4.0, 3.5, 3.0, 2.5]
    assert [event["value"] for event in history] == expected
    assert cold.current_value("curiosity") == expected[-1]
    assert cold.biography_average("curiosity") is not None


@pytest.mark.parametrize("result", ["missing", "deferred", "timeout", "foreign", "prebirth", "web", "stale"])
def test_uncertain_investigation_preserves_tendency(investigating, result):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    if result == "stale":
        d._curiosity.current = lambda: False
    if result == "prebirth":
        d._curiosity.born_at = time.time() + 3600
    _inquiry(db, result if result in {"missing", "deferred", "timeout"} else "productive",
             bond="foreign" if result == "foreign" else "current-bond",
             source="wondering_generated" if result == "web" else "explicit_owner_flag")
    chat.return_value.message.content = "RESOLVED: I learned a great deal"
    d._loop()
    assert d.temperament.current_value("curiosity") == 4.0


def test_resolution_marker_cannot_supply_its_own_outcome(investigating):
    d, db, _ = investigating
    obj = drive.project_curiosity_object(db, _inquiry(db, "missing"))
    event = drive.write_curiosity_resolution_seam_call(
        curiosity_object=obj, temperament=d.temperament, subjective_duration=d._curiosity.duration,
        resolution_marker_type="explicit_owner_resolved", resolution_marker_utc=time.time(),
    )
    assert event.temperament_event_id is None and event.delta_applied == 0
    assert d.temperament.current_value("curiosity") is None


@pytest.fixture(scope="module")
def real_gate():
    from daemon.maez_daemon import _cycle_doorman_gate_decision
    return _cycle_doorman_gate_decision


@pytest.fixture
def quiet_cycle(real_gate, body, wake, monkeypatch):
    from daemon import maez_daemon as md

    d, _, _ = body
    monkeypatch.setattr(md, "_cycle_doorman_gate_decision", real_gate)
    wake[3].decide = Mock(return_value=SimpleNamespace(wake=False))
    d._last_cycle_doorman_salient_perception = md._cycle_salient_perception_state(
        screen_obs=None, signal_availability_key=md._cycle_signal_availability_key(
            screen_obs=None, camera_state=d._camera_presence_state))
    snapshot = d._main_cycle_snapshot
    disk = {"/": {"percent": 76, "used_gb": 76, "total_gb": 100}}
    d._main_cycle_snapshot = lambda: dict(snapshot(), disk=disk)
    d._recent_thought_axes = [extract_axes(d._main_cycle_snapshot(), git_dirty_count=0)]
    d._last_alert_time = 0
    d.CPU_THRESHOLD, d.RAM_THRESHOLD, d.GPU_TEMP_THRESHOLD = 95, 90, 85
    d.DISK_THRESHOLD, d.CPU_STREAK_REQUIRED, d.ALERT_COOLDOWN = 10, 2, 1800
    del d._check_and_alert
    send = Mock()
    scan = Mock(return_value={"total_bytes": 200 * 1024 * 1024})
    monkeypatch.setattr(md, "disk_scan", scan, raising=False)
    monkeypatch.setattr(md, "disk_msg", lambda _: "cleanup", raising=False)
    monkeypatch.setattr(md, "send_dev", send)
    return d, disk, scan, send


@pytest.mark.parametrize("enabled", ["1", "0"])
@pytest.mark.parametrize("cycle,skips", [(20, 0), (240, 0), (21, 240)])
def test_quiet_cycles_do_housekeeping_without_model_or_disk_pitch(quiet_cycle, cycle, skips, enabled, monkeypatch):
    d, _, scan, send = quiet_cycle
    monkeypatch.setenv("MAEZ_CYCLE_DOORMAN_ENABLED", enabled)
    d._cycles_since_last_thought = skips
    d.cycle_count, d.stop = cycle - 1, cycle
    d._loop()
    assert sys.modules["skills.evolution_engine"].check_and_revert.call_count == int(cycle % 20 == 0)
    scan.assert_not_called()
    send.assert_not_called()
    d._run_reasoning_turn.assert_not_called()


@pytest.mark.parametrize("enabled", ["1", "0"])
def test_internal_wake_and_survival_alert_are_independent(quiet_cycle, enabled, monkeypatch):
    d, disk, _, send = quiet_cycle
    monkeypatch.setenv("MAEZ_CYCLE_DOORMAN_ENABLED", enabled)
    d._get_wake_store = lambda: SimpleNamespace(claim_due=lambda **kw: [{"id": "self", "note": "revisit"}])
    d.stop = 1
    d._loop()
    d._run_reasoning_turn.assert_called_once()
    send.assert_not_called()
    disk["/"]["percent"] = 91
    assert d._check_and_alert(d._main_cycle_snapshot())
    assert "9.0% free" in send.call_args.args[0]


def test_no_repeat_after_a_silent_first_look(quiet_cycle, monkeypatch):
    d, _, _, _ = quiet_cycle
    monkeypatch.setenv("MAEZ_CYCLE_DOORMAN_ENABLED", "0")
    d._recent_thought_axes.clear()
    d.stop = 3
    d._loop()
    d._run_reasoning_turn.assert_called_once()


def test_disk_is_visible_and_critical_gpu_still_alerts(quiet_cycle):
    from core.memory.perception import format_snapshot

    d, _, _, send = quiet_cycle
    snap = d._main_cycle_snapshot()
    snap["cpu"]["core_count"] = 8
    snap["ram"].update(used_gb=1, total_gb=10)
    snap.update(timestamp="now", top_processes_cpu=[], top_processes_mem=[],
                network=dict(send_rate_mbps=0, recv_rate_mbps=0))
    assert "Disk /: 76/100 GB (76%)" in format_snapshot(snap)
    assert d._check_and_alert(dict(snap, gpu={"temperature_c": 92}))
    assert "GPU temp" in send.call_args.args[0]


def test_pressure_cannot_bypass_chat_or_host_guard(tmp_path):
    r = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    for kwargs in (dict(host_strain=0.9), dict(owner_idle_s=0)):
        assert not r.evaluate_consolidation(raw_since_last=1000, **kwargs).should_run


def test_initial_tendency_requires_distinct_investigations(investigating):
    d, db, chat = investigating
    chat.return_value.message.content = "RESOLVED: done"
    first = _inquiry(db, "productive")
    d.stop = 1
    d._loop()
    assert d.temperament.current_value("curiosity") is None
    obj = drive.project_curiosity_object(db, first)
    event = drive.write_curiosity_resolution_seam_call(
        curiosity_object=obj, temperament=d.temperament, subjective_duration=d._curiosity.duration,
        resolution_marker_type="explicit_self_resolved", resolution_marker_utc=time.time(),
        desk=d._curiosity, ledger=db.test_ledger,
    )
    assert event.temperament_event_id is None
    _inquiry(db, "productive", root="independent")
    d.stop += 1
    d._loop()
    assert d.temperament.current_value("curiosity") == 10.0
    assert d.temperament.history("curiosity")[0]["prior_value"] is None


def test_idle_broker_samples_quietly_then_wakes_on_change(quiet_cycle, monkeypatch):
    d, _, _, _ = quiet_cycle
    monkeypatch.setenv("MAEZ_CYCLE_DOORMAN_ENABLED", "1")
    monkeypatch.setenv("MAEZ_SALIENCE_BROKER_ENABLED", "1")
    d._lean_idle_time_facts = d._lean_idle_open_loops = d._lean_idle_recent_private_thoughts = lambda: {}
    d._lean_idle_body_state = Mock(return_value={"backup_freshness": "current"})
    d._assign_salience_arm = Mock(return_value={"broker_rescue": False})
    d._record_salience_outcomes = Mock()
    for i in range(2):
        d._cycles_since_last_thought = 240
        d.stop = i + 1
        d._loop()
        d._run_reasoning_turn.assert_not_called()
    d._lean_idle_body_state.return_value = {"backup_freshness": "late"}
    d._cycles_since_last_thought = 240
    d.stop += 1
    d._loop()
    d._run_reasoning_turn.assert_called_once()
    assert d._assign_salience_arm.call_args.args[0][0]["fact_key"] == "body_state"


@pytest.mark.parametrize("case", ["other_content", "already_verified", "self_selected", "external"])
def test_linked_processing_does_not_make_a_forecast_independent(tmp_path, monkeypatch, case):
    from daemon.maez_daemon import MaezDaemon
    from memory import memory_manager as mm

    d = object.__new__(MaezDaemon)
    ledger = d._outreach_ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "beliefs.db")
    cid = ledger.record_claim("port", "open", domain="verifiable_world", source_kind="workshop",
                              source_memory_id="raw-0", prior_confidence=0.8)
    r = d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    d.memory = _build_mm([_raw_row(f"raw-{i}", ("closed" if case == "other_content" else "open") if i == 0 else f"control-{i}",
                                   trust_tier="untrusted" if case == "external" else "self_observed")
                          for i in range(12)], tmp_dir=tmp_path)
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: "open")
    monkeypatch.setattr(mm, "_consolidate_external_with_chunking", lambda **kw: "open")
    d.memory.migrate_wings = Mock(return_value=0)

    def verify():
        assert ledger.record_verification(cid, verdict="confirmed", verifier_kind="tool_execution",
                                          evidence_ref="measured", self_selected=case == "self_selected")

    if case == "already_verified":
        verify()
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    if case != "already_verified":
        verify()
    assert r.consolidations_fruitful == 1
    assert r.record_consolidation_outcome(ledger) == 0
    assert r.threshold == rhythm.INIT_THRESHOLD
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    assert r.consolidations_fruitful == 1


@pytest.mark.parametrize("noise", ["repeat", "reuse", "untied", "weak", "ambiguous", "wrong_status", "off"])
def test_noisy_or_reused_evidence_cannot_move_existing_tendency(investigating, noise, monkeypatch):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    wid = _inquiry(db, "spent" if noise == "wrong_status" else "productive")
    if noise == "off":
        monkeypatch.setenv("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED", "0")
    if noise == "reuse":
        other = db.add("Another", source="manual", bond_id="current-bond")
        db.record_probe(other, "read", "other output", "", 0, "other output", True, execution_root_id="a-0")
    if noise in {"repeat", "untied", "weak", "ambiguous"}:
        with db._conn() as c:
            if noise == "repeat":
                c.execute("UPDATE wondering_probes SET stdout='gauge channel', learning='gauge channel'")
            elif noise == "untied":
                c.execute("UPDATE wondering_probes SET evidence_tied=0")
            elif noise == "weak":
                c.execute("UPDATE wondering_probes SET learning='unrelated finding'")
            else:
                c.execute("UPDATE wondering_probes SET stdout='', learning=? WHERE execution_root_id='a-0'",
                          (wonderings.LEARNING_NO_OUTPUT,))
    chat.return_value.message.content = "RESOLVED: I learned a great deal"
    d._loop()
    assert db.get(wid)["status"] == "resolved"
    assert len(d.temperament.history("curiosity")) == 1


def test_signed_changes_share_one_absolute_daily_budget(investigating):
    d, db, _ = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    deltas = []
    for i, result in enumerate(("spent", "productive", "spent")):
        wid = _inquiry(db, result, root=f"run-{i}")
        if result == "productive":
            drive.resolve_curiosity_object(db, wondering_id=wid, conclusion="done",
                                            resolution_marker_type="explicit_self_resolved",
                                            resolution_marker_utc=time.time())
        else:
            db.abandon(wid, "done")
        event = drive.write_curiosity_resolution_seam_call(
            curiosity_object=drive.project_curiosity_object(db, wid), temperament=d.temperament,
            subjective_duration=d._curiosity.duration,
            resolution_marker_type="explicit_self_resolved" if result == "productive" else "abandoned",
            resolution_marker_utc=time.time(),
            desk=d._curiosity, ledger=db.test_ledger, daily_delta_budget=0.75,
        )
        deltas.append(event.delta_applied)
    assert deltas == [-0.5, 0.25, 0.0]
    assert d.temperament.current_value("curiosity") == 3.75


@pytest.mark.parametrize("enabled", ["0", "1"])
def test_changed_screen_survives_preemption_and_quiets_after_review(quiet_cycle, monkeypatch, enabled):
    from core.routing.cancellable_brain_call import BrainPreempted

    d, _, _, _ = quiet_cycle
    monkeypatch.setenv("MAEZ_CYCLE_DOORMAN_ENABLED", enabled)
    d._last_cycle_doorman_salient_perception["screen_activity"] = "different"
    d._run_reasoning_turn.side_effect = [BrainPreempted("owner"), "HEARTBEAT_OK"]
    d.stop = 3
    d._loop()
    assert d._run_reasoning_turn.call_count == 2


@pytest.mark.parametrize("signal", ["new_failures", "open_wants", "memory_delta", "attention_wake"])
def test_default_signature_gate_recognizes_actual_delta(real_gate, signal):
    from core.cognition.cycle_doorman import DoormanSignals
    signals = DoormanSignals(False, 0, 0, False, False, False, 0, None)
    setattr(signals, signal, 1 if signal in {"open_wants", "new_failures"} else True)
    gate = real_gate(doorman_enabled=False, current_signature="x", last_thought_signature="x",
                     quiet_skips=0, min_floor=None, signals=signals)
    assert gate.wake
    if signal == "attention_wake":
        assert gate.reason_code == "wake_attention"


def test_preempted_after_memory_read_does_not_consume_pressure(dreaming, monkeypatch):
    d, _, chat = dreaming
    monkeypatch.setenv("MAEZ_DREAM_SYNTHESIS_ENABLED", "1")
    d._regulation_organ.presence_vitals.return_value["consolidation_pressure"] = 0.9

    def read(**kwargs):
        d._last_owner_interaction_ts = time.time()
        return {"documents": ["a"] * 12}

    d.memory.recent_raw.side_effect = read
    d._loop()
    d.memory.recent_raw.assert_called_once()
    chat.assert_not_called()
    debt = dream_state.DreamPressure(debt=0.9)
    assert not d.dream.should_run_now(time.time(), pressure=debt)
    assert d.dream.should_run_now(time.time() + 3600, pressure=debt)


@pytest.mark.parametrize("daily,external", [("NOTHING", None), ("Saved.", "NOTHING"), (None, "NOTHING")])
def test_declined_shelf_consumes_only_its_own_batch(tmp_path, monkeypatch, daily, external):
    from daemon.maez_daemon import MaezDaemon
    from memory import memory_manager as mm

    d = object.__new__(MaezDaemon)
    d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    rows = [_raw_row(f"ext-{i}", "outside", trust_tier="untrusted") for i in range(12)]
    if daily:
        rows.extend(_raw_row(f"inside-{i}", "inside", trust_tier="self_observed") for i in range(12))
    m = d.memory = _build_mm(rows, tmp_dir=tmp_path)
    m.migrate_wings = Mock(return_value=0)
    old = m._get_last_consolidation()
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: daily)
    ext = Mock(return_value=external)
    monkeypatch.setattr(mm, "_consolidate_external_with_chunking", ext)
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    assert m._get_last_consolidation() > old
    assert m._LAST_EXTERNAL_CONSOLIDATION_FILE.exists()
    assert (m._get_last_external_consolidation() > old) == bool(external)
    assert d._organic_rhythm.consecutive_failures == int(external is None)
    ext.return_value = "Now stored."
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    assert ext.call_count == 1 + int(external is None)
    assert len(m.external_digests.add_calls) == int(external is None)


@pytest.mark.parametrize("returns,expected", [
    (["NOTHING", "NOTHING"], "NOTHING"), (["part", ""], None),
    (["one", "two", ""], None), (["one", "NOTHING"], "one"),
])
def test_map_reduce_cannot_credit_missing_chunks(monkeypatch, returns, expected):
    from core import llm_client
    from memory import memory_manager as mm

    monkeypatch.setattr(mm, "_CONSOLIDATE_CHAR_BUDGET", 1000)
    chat = Mock(side_effect=[SimpleNamespace(message=SimpleNamespace(content=s)) for s in returns])
    monkeypatch.setattr(llm_client, "chat", chat)
    assert mm._consolidate_with_chunking(memory_texts=["a"*600, "b"*600], soul="", logger_=Mock()) == expected
    assert chat.call_count == len(returns)


def test_duplicate_bonded_encounter_is_one_sample(investigating):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    _inquiry(db, "productive", root="one")
    _inquiry(db, "productive", root="two", encounter="one")
    chat.return_value.message.content = "RESOLVED: done"
    d.stop = 2
    d._loop()
    assert len(d.temperament.history("curiosity")) == 2


def test_local_probe_output_alone_cannot_shape_temperament(investigating):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    _inquiry(db, "productive", testimony=False)
    with db._conn() as c:
        c.execute("UPDATE wondering_probes SET resolved_from_card_at=NULL")
    chat.return_value.message.content = "RESOLVED: done"
    d._loop()
    assert len(d.temperament.history("curiosity")) == 1


@pytest.mark.parametrize("block", ["active", "unknown", "foreground", "stale", "hot", "safe"])
def test_real_organic_loop_will_yield_even_with_a_large_backlog(tmp_path, monkeypatch, block):
    from daemon.maez_daemon import MaezDaemon
    from core.routing import brain_gateway

    d = object.__new__(MaezDaemon)
    d.running = True
    d._run_consolidation_pass = Mock(return_value=None)
    d._curiosity_checkin = Mock()
    d._last_owner_interaction_ts = None if block == "unknown" else time.time() - 900
    if block == "active":
        d._rohit_active_until = time.time() + 1
    if block == "foreground":
        monkeypatch.setattr(brain_gateway.GATEWAY, "_ordinary_waiters", 1)
    d._regulation_organ = Mock()
    d._regulation_organ.presence_vitals.return_value = {
        "strain": 0.1, "gpu_temp_c": {"hot": 95, "stale": None}.get(block, 46),
        "gpu_headroom_c": None if block == "stale" else 10,
    }
    fresh = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    monkeypatch.setattr(rhythm, "OrganicRhythm", lambda: fresh)
    d.memory = Mock()
    d.memory._get_last_consolidation.return_value.timestamp.return_value = time.time() - 40000
    d.memory.count_unconsolidated_raw.return_value = 500

    def sleep(_):
        if d.memory.count_unconsolidated_raw.called:
            d.running = False

    monkeypatch.setattr(time, "sleep", sleep)
    d._consolidation_loop()
    assert d._run_consolidation_pass.call_count == int(block == "safe")


def test_unsummarized_prediction_never_supplies_utility(tmp_path, monkeypatch):
    from daemon.maez_daemon import MaezDaemon
    from memory import memory_manager as mm

    d = object.__new__(MaezDaemon)
    db = d._outreach_ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "beliefs.db")
    cid = db.record_claim("port", "open", domain="verifiable_world", source_kind="workshop",
                          source_memory_id="raw-0", prior_confidence=0.8)
    d.memory = _build_mm([_raw_row(f"raw-{i}", "open" if i == 0 else f"control-{i}", trust_tier="self_observed")
                          for i in range(12)], tmp_dir=tmp_path)
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: "An unrelated note." * 20)
    d.memory.migrate_wings = Mock(return_value=0)
    r = d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    assert db.record_verification(cid, verdict="confirmed", verifier_kind="tool_execution",
                                  evidence_ref="later independent check")
    assert r.record_consolidation_outcome(db) == 0
    assert r.threshold == rhythm.INIT_THRESHOLD


def test_subsequent_retrieval_is_measured_without_rewarding_exposure(tmp_path, monkeypatch):
    from daemon.maez_daemon import MaezDaemon
    from memory import memory_manager as mm

    d = object.__new__(MaezDaemon)
    d.memory = _build_mm([_raw_row(f"raw-{i}", "the latch was fixed", trust_tier="self_observed")
                          for i in range(12)], tmp_dir=tmp_path)
    monkeypatch.setattr(mm, "_consolidate_with_chunking", lambda **kw: "The door latch was fixed.")
    d.memory.migrate_wings = Mock(return_value=0)
    r = d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)
    t = r.threshold
    assert r.record_consolidation_outcome(None) == 0
    assert r.snapshot()["daily_artifacts_recalled"] == 0
    d.memory.recall_for_telegram_living("hey is the door okay?")
    r = rhythm.OrganicRhythm(r.state_path)
    assert r.record_consolidation_outcome(None) == 0
    assert r.snapshot()["daily_artifacts_recalled"] == 1
    assert r.threshold == t
    r.record_consolidation_outcome(None)
    assert r.snapshot()["daily_artifacts_recalled"] == 1


def test_missing_recall_telemetry_cannot_block_subsequent_work(tmp_path, monkeypatch):
    from core.memory import memory_scoring

    r = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    link = rhythm.ConsolidationLink.from_rows("daily-1", [{"id": "r", "content": "open"}])
    assert r.record_consolidation_result(links=(link,))
    monkeypatch.setattr(memory_scoring, "get_stats", Mock(side_effect=OSError("unavailable")))
    assert r.record_consolidation_outcome(None) == 0
    assert r.snapshot()["daily_artifacts_recalled"] == 0


@pytest.mark.parametrize("finish,consumed", [("length", False), ("stop", True)])
def test_dream_only_marks_a_finished_review_and_never_queues(dreaming, monkeypatch, finish, consumed):
    d, _, chat = dreaming
    monkeypatch.setenv("MAEZ_DREAM_SYNTHESIS_ENABLED", "1")
    d._regulation_organ.presence_vitals.return_value["consolidation_pressure"] = 0.9
    chat.return_value = SimpleNamespace(message=SimpleNamespace(content="NOTHING"), finish_reason=finish)
    d._loop()
    assert chat.call_args.kwargs["idle_only"] is True
    assert d.dream.should_run_now(time.time() + 3600, pressure=dream_state.DreamPressure(debt=0.9)) != consumed
    assert not d.dream.list_pending()


def test_truncated_chunk_cannot_decline_or_advance_watermark(tmp_path, monkeypatch):
    from core import llm_client

    mm = _build_mm([_raw_row(f"row-{i}", "data") for i in range(12)], tmp_dir=tmp_path)
    old = mm._get_last_consolidation()
    monkeypatch.setattr(llm_client, "chat", Mock(return_value=SimpleNamespace(
        message=SimpleNamespace(content="NOTHING"), finish_reason="length")))
    assert mm.consolidate_daily(allow_expand_48h=False) is None
    assert mm._get_last_consolidation() == old
    assert not mm.daily.add_calls


@pytest.mark.parametrize("when", ["first", "second"])
def test_preempted_shelf_retains_its_inputs_without_failure(tmp_path, monkeypatch, when):
    from daemon.maez_daemon import MaezDaemon
    from core import llm_client
    from core.routing.cancellable_brain_call import BrainPreempted

    d = object.__new__(MaezDaemon)
    d._organic_rhythm = rhythm.OrganicRhythm(tmp_path / "rhythm.json")
    rows = [_raw_row(f"ext-{i}", "outside", trust_tier="untrusted") for i in range(12)]
    rows.extend(_raw_row(f"inside-{i}", "inside", trust_tier="self_observed") for i in range(12))
    m = d.memory = _build_mm(rows, tmp_dir=tmp_path)
    m.migrate_wings = Mock(return_value=0)
    old = m._get_last_consolidation()

    def ready():
        if chat.call_count and (when == "first" or m.daily.add_calls):
            raise BrainPreempted("foreground")

    chat = Mock(return_value=SimpleNamespace(message=SimpleNamespace(content="recorded"), finish_reason="stop"))
    monkeypatch.setattr(llm_client, "chat", chat)
    with pytest.raises(BrainPreempted):
        d._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False, check_ready=ready)
    assert chat.call_count == 1
    assert chat.call_args.kwargs["idle_only"] is True
    assert not m.external_digests.add_calls
    assert (m._get_last_consolidation() > old) == (when == "second")
    assert m._get_last_external_consolidation() == old
    assert d._organic_rhythm.consecutive_failures == 0


def test_duplicate_propositions_do_not_identify_a_prediction(tmp_path):
    link = rhythm.ConsolidationLink.from_rows("daily", [{"id": "a", "content": "open"},
                                                       {"id": "b", "content": "open"}], summary="open")
    assert not link.retained_sources


@pytest.mark.parametrize("result", ["productive", "spent"])
def test_approval_and_tool_results_cannot_stand_in_for_an_owner_outcome(investigating, result):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    _inquiry(db, result, testimony=False)
    chat.return_value.message.content = "RESOLVED: done" if result == "productive" else "ABANDON: done"
    d._loop()
    assert d.temperament.current_value("curiosity") == 4.0


def test_abandonments_of_older_work_share_the_actual_write_day_budget(investigating):
    d, db, _ = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    for i in range(2):
        wid = _inquiry(db, "spent", root=f"earlier-{i}")
        with db._conn() as c:
            offset = (i + 1) * 86400
            c.execute("UPDATE wonderings SET created_at=created_at-? WHERE id=?", (offset, wid))
            c.execute("UPDATE wondering_drive_metadata SET created_at=created_at-? WHERE wondering_id=?",
                      (offset, wid))
            c.execute("""UPDATE wondering_probes SET created_at=created_at-?,
                         resolved_from_card_at=resolved_from_card_at-? WHERE wondering_id=?""",
                      (offset, offset, wid))
        db.abandon(wid, "done")
        drive.write_curiosity_resolution_seam_call(
            curiosity_object=drive.project_curiosity_object(db, wid), temperament=d.temperament,
            subjective_duration=d._curiosity.duration, resolution_marker_type="abandoned",
            resolution_marker_utc=time.time(),
            desk=d._curiosity, ledger=db.test_ledger, daily_delta_budget=0.5,
        )
    assert d.temperament.current_value("curiosity") == 3.5


def test_conflicting_initial_outcomes_leave_cold_curiosity_unknown(investigating):
    d, db, chat = investigating
    for i, result in enumerate(("productive", "spent")):
        _inquiry(db, result, root=f"encounter-{i}")
        chat.return_value.message.content = "RESOLVED: done" if not i else "ABANDON: done"
        d.stop = i + 1
        d._loop()
    assert d.temperament.current_value("curiosity") is None


@pytest.mark.parametrize("mismatch", ["anonymous", "wrong_sign", "conflict", "other_roots", "self", "consent"])
def test_unconfirmed_bonded_outcomes_abstain(investigating, mismatch):
    d, db, chat = investigating
    d.temperament.record_event(parameter="curiosity", value=4.0)
    wid = _inquiry(db, "productive", testimony=mismatch == "conflict")
    roots = ["a-0", "a-1"] if mismatch != "other_roots" else ["a-0", "other"]
    topic = drive.investigation_outcome_topic("current-bond", wid, drive._hmac_shaped_digest("a"), roots)
    domain, source, value = {
        "self": ("self_observation", "maez_reflection", "progress"),
        "consent": ("owner_consent", "owner_consent", "granted"),
    }.get(mismatch, ("personal_testimony", "owner_testimony",
                     "no_progress" if mismatch in {"wrong_sign", "conflict"} else "progress"))
    db.test_ledger.record_claim(
        topic, value, domain=domain, source_kind=source, predicate="investigation.progress",
        source_memory_id=None if mismatch == "anonymous" else "other-event",
    )
    chat.return_value.message.content = "RESOLVED: done"
    d._loop()
    assert db.get(wid)["status"] == "resolved"
    assert d.temperament.current_value("curiosity") == 4.0
