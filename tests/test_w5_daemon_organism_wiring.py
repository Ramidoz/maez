# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Track A daemon joins. All receipts, sensors, ledgers and model replies are fixtures."""

from contextlib import closing
import json
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest

from core.cognition import envelope_builder as envelopes
from core.cognition.self_chronology import ApertureCoverage, SelfEvent
from core.governance import o1_first_memory as o1
from core.plastic.competence_proprioceptor import CognitiveOutcome, StructuralFeatures
from tests.test_causal_psr_shadow_observer import receipt
from tests.test_deliberate_web_search import engine as engine
from tests.test_jetson_phase3_live_shadow import FLAG as INNOVATION, signed
from tests.test_jetson_physiology import (
    KEY,
    ROUTE,
    aurora as aurora,
    configured as configured,
    report,
)
from tests.test_o1_first_memory import REFLECTION, born as born, ceremony as ceremony
from tests.test_slice7_unblock_cognition import _count7, _reply7
from tests.test_slice8a_continuity_and_reasoning_posture import _SNAP8, _daemon8, live8 as live8
from tests.test_watchdog_standby_and_attention import _Boundary, wake as wake

CHRONOLOGY = "MAEZ_SELF_CHRONOLOGY_ENVELOPE"
COMPETENCE = "MAEZ_COMPETENCE_SHADOW"
PSR = "MAEZ_CAUSAL_PSR_SHADOW"
EVENTS = (SelfEvent("skill_attempt", 7, 2), SelfEvent("skill_attempt", 8, 4))
SCANS = (ApertureCoverage(2, 5, 1),)
DRAFT = "Attempt #8 at 00:00:02Z before attempt #7."
FEATURES = StructuralFeatures(55, 1024, SCANS[0], 0, 0, 0, 0, 1)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in (CHRONOLOGY, COMPETENCE, PSR, INNOVATION):
        monkeypatch.delenv(name, raising=False)
    for name in ("MAEZ_DATA", "MAEZ_HOME", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path / "boot"))
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "0")
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    monkeypatch.setenv("MAEZ_TRANSITION_SHADOW", "0")
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_SEMANTIC_AUDIT", "0")
    from daemon import maez_daemon as md

    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setattr(md, "LEDGER_DB_PATH", tmp_path / "absent.db")
    monkeypatch.setattr(md, "_s7_internal_channel_trusted", lambda _: True)
    monkeypatch.setattr(md, "cockpit_core_enabled", lambda: False)
    return md


@pytest.fixture
def daemon(isolated):
    d = object.__new__(isolated.MaezDaemon)
    yield d
    d._close_organism_shadows()


def test_passive_body_routes_and_fast_liveness(aurora, monkeypatch, tmp_path):
    from core.actions.action_engine import ActionEngine
    from core.body.live_schema_bridge import LiveBodySchemaBridge

    app, d = aurora
    d.actions = object.__new__(ActionEngine)
    d._operator_health = lambda: {"status": "running"}
    d._jetson_physiology_health = Mock(return_value={})
    for flag in (COMPETENCE, PSR):
        monkeypatch.setenv(flag, "1")
    client = app.test_client()
    assert client.get("/operator/health").json["status"] == "running"
    assert not hasattr(d, "_body_schema_bridge")
    result = client.get("/operator/body_schema")
    assert result.status_code == 200
    full = result.json
    bridge = d._body_schema_bridge
    assert isinstance(bridge, LiveBodySchemaBridge)
    assert full["snapshot_sha256"] == bridge.operator_payload()["snapshot_sha256"]
    assert full["live_influence"] is False
    probes = full["daemon_probes"]
    assert probes["actions"] == dict(memory_lens=True, workshop_reactor=True, worktree_lab=True)
    assert not probes["competence_shadow"] and not probes["causal_psr_shadow"]
    assert not (tmp_path / ".organism_shadow").exists()
    d._jetson_physiology_health.assert_not_called()
    health = client.get("/health").json["body_schema"]
    assert health == dict(
        snapshot_sha256=full["snapshot_sha256"],
        state_counts=full["counts"],
        changed_organs=[],
        live_influence=False,
    )
    assert d._body_schema_bridge is bridge

    from core.body.jetson_physiology import sign_report

    assert client.post(ROUTE, json=sign_report(report(), KEY)).status_code == 200
    updated = client.get("/operator/body_schema").json
    assert "jetson_witness" in updated["changed_organs"]
    assert updated["snapshot_sha256"] != full["snapshot_sha256"]
    assert updated["daemon_probes"]["jetson_store_available"] is True
    with patch.object(bridge, "poll", side_effect=RuntimeError("private")) as poll:
        assert client.get("/operator/health").status_code == 200
        poll.assert_not_called()
        failed = client.get("/health")
        assert failed.status_code == 200 and b"private" not in failed.data
        assert failed.json["body_schema"]["live_influence"] is False


def test_o1_ingress_tracks_actual_reservation_and_reflection(aurora, isolated, born, monkeypatch):
    app, d = aurora
    client = app.test_client()
    d.handle_message = Mock(return_value="fixture")

    def post():
        return client.post("/message", json={"text": "hello"})

    status = client.get("/operator/o1_status")
    assert status.status_code == 200
    assert status.json["status"] == "not_born" and status.json["staged_path"] is None
    assert post().json == {"reply": "fixture"}
    assert not isolated.LEDGER_DB_PATH.exists()
    monkeypatch.setattr(isolated, "LEDGER_DB_PATH", born)
    state = client.get("/operator/o1_status").json
    assert state["status"] == "pending_o1_delivery"
    assert state["staged_path"] == str(o1.inspect_o1_state(born).staged_path)
    assert "manifest_text" not in state
    for unified in (False, True):
        with patch.object(isolated, "cockpit_core_enabled", return_value=unified):
            held = post()
        assert held.status_code == 503
        assert held.json == dict(
            ok=False, error="o1_first_memory_pending", reason="pending_o1_delivery"
        )
    d.handle_message.assert_called_once()
    reflected = o1.record_o1_reflection(born, REFLECTION)
    assert client.get("/operator/o1_status").json["reflection_turn_id"] == reflected
    assert d._o1_traffic_hold() == (False, "o1_completed")
    assert post().json == {"reply": "fixture"}


def test_o1_integrity_error_fails_closed_after_authentication(aurora, isolated, monkeypatch):
    app, d = aurora
    client = app.test_client()
    d.handle_message = Mock(return_value="fixture")
    isolated.LEDGER_DB_PATH.write_bytes(b"corrupt")
    for broken in (False, True):
        if broken:
            monkeypatch.setattr(
                o1, "should_hold_ordinary_traffic", Mock(side_effect=OSError("private"))
            )
        response = client.post("/message", json={"text": "hello"})
        assert response.status_code == 503 and b"private" not in response.data
        assert response.json["reason"].startswith("integrity_error")
    monkeypatch.setattr(isolated, "_s7_internal_channel_trusted", lambda _: False)
    assert client.post("/message", json={"text": "hello"}).status_code == 403
    d.handle_message.assert_not_called()


def test_o1_holds_before_deferred_actions_and_preserves_heartbeat(
    wake, isolated, born, monkeypatch
):
    d, chat, *_ = wake
    monkeypatch.setattr(isolated, "LEDGER_DB_PATH", born)
    before = d.cycle_count
    d._shutdown_started = threading.Event()
    d._shutdown_started.wait = Mock(side_effect=_Boundary)
    chat.side_effect = _Boundary
    with pytest.raises(_Boundary):
        d._loop()
    d.actions.execute_pending.assert_not_called()
    chat.assert_not_called()
    assert d.cycle_count == before and d.last_cycle_time
    d._shutdown_started.wait.assert_called_once()
    o1.record_o1_reflection(born, REFLECTION)
    with pytest.raises(_Boundary):
        d._loop()
    d.actions.execute_pending.assert_called_once()
    chat.assert_called_once()


def test_o1_hold_restarts_watchdog_and_pacing_windows_on_release(wake):
    d, *_ = wake
    ordinary = (False, "not_born")
    d._o1_traffic_hold = Mock(side_effect=[ordinary, (True, "integrity_error"), ordinary])
    d._shutdown_started = Mock()
    d._main_cycle_snapshot = Mock(side_effect=OSError("skip inference"))
    d._pace_body_cycle = Mock(side_effect=[None, _Boundary()])
    duration = d._metacognitive_watchdog.observe_cycle_duration = Mock()
    with pytest.raises(_Boundary):
        d._loop()
    d._shutdown_started.wait.assert_called_once()
    duration.assert_not_called()
    assert [c.args[1] for c in d._pace_body_cycle.call_args_list] == [0.0, 0.0]


@pytest.mark.parametrize("flag", [None, "0", "yes", " 1 "])
def test_off_does_not_consume_inputs_or_touch_shadow_storage(daemon, flag, monkeypatch, tmp_path):
    from core.infra import paths

    if flag is not None:
        for name in (CHRONOLOGY, COMPETENCE, PSR):
            monkeypatch.setenv(name, flag)
    trap = Mock(side_effect=AssertionError("inactive shadow"))
    monkeypatch.setattr(paths, "data_dir", trap)
    monkeypatch.setattr(envelopes, "verify_reply_chronology", trap)
    daemon.actions = SimpleNamespace(technical_experience=None)
    daemon._bind_execution_receipt_shadow()
    assert daemon.actions.technical_experience is None
    assert daemon._observe_execution_receipt_shadow(object()) is None
    assert daemon._competence_shadow_pre_turn("x", object()) is None
    assert daemon._competence_shadow_observe_mechanical("x", object()) is None
    assert daemon._competence_shadow_observe_testimony("x", object()) is None
    assert daemon._verify_reply_chronology(DRAFT, object()) == ()
    trap.assert_not_called()
    assert not (tmp_path / ".organism_shadow").exists()
    assert not any(k.startswith(("_competence_", "_causal_psr_")) for k in vars(daemon))


def test_audit_envelope_legacy_bytes_and_verifier_privacy(daemon, isolated, monkeypatch):
    base = dict(surface="fixture", signals_present=[], signals_absent=[])
    extra = dict(self_events=EVENTS, apertures=SCANS)
    with patch.object(envelopes.time, "time", return_value=1234):
        old = daemon._build_audit_evidence_envelope(**base)
        assert json.dumps(daemon._build_evidence_envelope(**base, **extra)) == json.dumps(old)
    monkeypatch.setenv(CHRONOLOGY, "1")
    actual = daemon._build_audit_evidence_envelope(**base, **extra)
    assert actual["aperture_coverage"] == ["query partial [2/5] matches=1"]
    assert "PRECEDES" in actual["self_chronology"][0]
    zone = ZoneInfo("America/Chicago")
    with patch.object(isolated.logger, "warning") as warning:
        hits = daemon._verify_reply_chronology("private " + DRAFT, EVENTS)
        assert [v.kind for v in hits] == ["timestamp", "order"]
        logged = str(warning.call_args)
        assert "timestamp" in logged and "order" in logged and "2" in logged
        assert "private" not in logged and "Attempt" not in logged
        assert daemon._verify_reply_chronology("Attempt #8 at 18:00:02", EVENTS, owner_tz=zone)
    broken = Mock(side_effect=ValueError("private"))
    monkeypatch.setattr(envelopes, "verify_reply_chronology", broken)
    assert daemon._verify_reply_chronology(DRAFT, ()) == ()
    assert daemon._verify_reply_chronology(DRAFT, iter(())) == ()
    broken.assert_not_called()
    assert daemon._verify_reply_chronology(DRAFT, EVENTS) == ()
    broken.assert_called_once()


@pytest.mark.parametrize("enabled", [False, True])
def test_handle_message_forwards_only_opted_in_evidence(isolated, monkeypatch, enabled):
    from core.routing import prompt_budget
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    d = helper._build_daemon_for_handle_message()
    monkeypatch.setenv(CHRONOLOGY, str(int(enabled)))
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(prompt_budget, "evaluate_fail_safe", lambda *a, **kw: (None, False, "test"))
    verify = Mock(wraps=envelopes.verify_reply_chronology)
    monkeypatch.setattr(envelopes, "verify_reply_chronology", verify)
    with helper._handle_message_mock_stack(isolated, {}, reply=DRAFT):
        assert (
            d.handle_message(
                "How was the night?",
                source="web",
                temporal_packet="NOW",
                self_events=EVENTS,
                apertures=SCANS,
            )
            == DRAFT
        )
        kwargs = envelopes.build_envelope.call_args.kwargs
    assert ("self_events" in kwargs) == ("apertures" in kwargs) == enabled
    if enabled:
        assert kwargs["self_events"] == EVENTS and kwargs["apertures"] == SCANS
        verify.assert_called_once()
        assert verify.call_args.args[0] == DRAFT
    else:
        verify.assert_not_called()


def test_cycle_off_preserves_prompt_and_builder_call(monkeypatch):
    d, chat = _daemon8(monkeypatch)
    d._competence_cycle_ticket = Mock(return_value=None)
    chat.return_value = _reply7("quiet")
    builder = Mock(return_value=None)
    monkeypatch.setattr(envelopes, "build_envelope", builder)
    d._reason(_SNAP8)
    baseline = json.dumps(chat.call_args.kwargs["messages"])
    d._reason(_SNAP8, self_events=EVENTS, apertures=SCANS)
    assert json.dumps(chat.call_args.kwargs["messages"]) == baseline
    assert builder.call_args_list[0] == builder.call_args_list[1]
    d._competence_cycle_ticket.assert_not_called()
    assert not hasattr(d, "_competence_shadow_bridge")


def _shadow_rows(tmp_path):
    path = tmp_path / ".organism_shadow" / "competence_shadow.db"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(
            "SELECT turn_id, stream, payload, live_influence FROM competence_shadow_events ORDER BY seq"
        ).fetchall()


def test_legacy_cycle_abstains_without_measured_context(monkeypatch, tmp_path):
    from core.cognition.waking_thought import WakingThought
    from core.routing import generation_boundary

    d, chat = _daemon8(monkeypatch)
    monkeypatch.setenv(COMPETENCE, "1")
    monkeypatch.setattr(WakingThought, "begin", Mock(return_value=None))
    chat.return_value = _reply7("done")
    try:
        with patch.object(generation_boundary, "context_window", return_value=None):
            assert d._reason(_SNAP8) == "done"
        assert not (tmp_path / ".organism_shadow").exists()
        assert d._reason(_SNAP8) == "done"
        ticket, label = _shadow_rows(tmp_path)
        features = json.loads(ticket[2])["features"]
        assert features["prompt_tokens"] == _count7(chat.call_args.kwargs["messages"])
        assert label[1] == "mechanical" and label[0] == ticket[0]
    finally:
        d._close_organism_shadows()


@pytest.mark.parametrize("draft, expected_error", [(DRAFT, True), ("The work is done.", False)])
def test_cycle_precommits_before_model_and_scores_only_the_witnessed_head(
    live8, monkeypatch, tmp_path, draft, expected_error
):
    d, chat, *_ = live8
    monkeypatch.setenv(COMPETENCE, "1")
    monkeypatch.setenv(CHRONOLOGY, "1")
    builder = Mock(return_value=None)
    monkeypatch.setattr(envelopes, "build_envelope", builder)
    at_inference = []

    def infer(**kw):
        at_inference.extend(_shadow_rows(tmp_path))
        return _reply7(draft)

    chat.side_effect = infer
    try:
        assert d._reason(_SNAP8, self_events=iter(EVENTS), apertures=SCANS) == draft
        assert tuple(builder.call_args.kwargs["self_events"]) == EVENTS
        assert tuple(builder.call_args.kwargs["apertures"]) == SCANS
        rows = _shadow_rows(tmp_path)
        assert len(rows) == 2 and at_inference == rows[:1]
        assert rows[0][0] == rows[1][0] and rows[0][0]
        assert [r[1] for r in rows] == [None, "mechanical"]
        assert [r[3] for r in rows] == [0, 0]
        assert json.loads(rows[1][2])["error"] is expected_error
        features = json.loads(rows[0][2])["features"]
        assert features["prompt_tokens"] == _count7(chat.call_args.kwargs["messages"])
        assert features["n_ctx"] == 100000
        assert features["aperture"]["observed_count"] == 2
        assert features["aperture"]["total_count"] == 5
        assert draft not in str(rows)
        assert (tmp_path / ".organism_shadow").stat().st_mode & 0o777 == 0o700
        assert d._competence_shadow_bridge.verify_integrity()
    finally:
        d._close_organism_shadows()


def test_competence_unknowns_wrong_stream_and_independent_testimony(daemon, monkeypatch, tmp_path):
    monkeypatch.setenv(COMPETENCE, "1")
    ticket = daemon._competence_shadow_pre_turn("abc", FEATURES)
    assert ticket.live_influence is False
    testimony = CognitiveOutcome(support="SUPPORTED")
    daemon._competence_shadow_observe_mechanical("abc", testimony)
    daemon._competence_shadow_observe_mechanical("abc", CognitiveOutcome())
    assert len(_shadow_rows(tmp_path)) == 1
    daemon._competence_shadow_observe_testimony("abc", testimony)
    daemon._competence_shadow_observe_mechanical("abc", CognitiveOutcome(parse_failed=True))
    assert [r[1] for r in _shadow_rows(tmp_path)] == [None, "testimony", "mechanical"]
    monkeypatch.setenv(COMPETENCE, "0")
    assert daemon._competence_shadow_pre_turn("def", FEATURES) is None
    assert len(_shadow_rows(tmp_path)) == 3


def test_shadow_setup_is_outside_live_inference_timers(live8, isolated, monkeypatch):
    from core.cognition import waking_thought
    from core.plastic import bridge, senses

    d, chat, *_ = live8
    monkeypatch.setenv(COMPETENCE, "1")
    clock = Mock(wraps=isolated.time)
    clock.monotonic.return_value = 100.0
    monkeypatch.setattr(isolated, "time", clock)
    monkeypatch.setattr(waking_thought, "time", clock)
    organ = Mock()
    organ.format_body_feel.return_value = ""
    organ._cached_nm_snapshot = {}
    organ.begin_inference_episode.return_value = SimpleNamespace(
        episode_id="fixture",
        transmitted_temperature=0.7,
        transmitted_top_p=None,
        transmitted_min_p=None,
    )
    monkeypatch.setattr(bridge, "live_plastic_active", lambda: True)
    monkeypatch.setattr(bridge, "get_live_plastic_organ", lambda: organ)
    monkeypatch.setattr(senses, "sense_body", lambda **kw: {})
    pre_turn = d._competence_shadow_pre_turn

    def slow_pre_turn(*args):
        clock.monotonic.return_value += 30
        return pre_turn(*args)

    def infer(**kw):
        clock.monotonic.return_value += 1
        return _reply7("done")

    d._competence_shadow_pre_turn = slow_pre_turn
    chat.side_effect = infer
    try:
        assert d._reason(_SNAP8) == "done"
        assert clock.monotonic.return_value == 131.0
        assert organ.finish_inference_episode.call_args.kwargs["latency_ms"] == 1000
        assert organ.enqueue_action.call_args.kwargs["duration_ms"] == 1000
        assert chat.call_args.kwargs["wake_frame"].efforts[0].elapsed == 1
    finally:
        d._close_organism_shadows()


@pytest.mark.parametrize("unconfirmed", [0, 1])
def test_unconfirmed_generation_can_be_repaired_but_cannot_teach(
    live8, monkeypatch, tmp_path, unconfirmed
):
    d, chat, *_ = live8
    monkeypatch.setenv(COMPETENCE, "1")
    replies = [_reply7("cut", "length"), _reply7("repaired")]
    replies[unconfirmed]._terminal_confirmed = False
    chat.side_effect = replies
    try:
        d._reason(_SNAP8)
        assert chat.call_count == 2
        assert [row[1] for row in _shadow_rows(tmp_path)] == [None]
    finally:
        d._close_organism_shadows()


def test_competence_refuses_nonprivate_directory_without_changing_permissions(
    daemon, monkeypatch, tmp_path
):
    monkeypatch.setenv(COMPETENCE, "1")
    directory = tmp_path / ".organism_shadow"
    directory.mkdir()
    directory.chmod(0o755)
    assert daemon._competence_shadow_pre_turn("abc", FEATURES) is None
    assert not list(directory.iterdir())
    assert directory.stat().st_mode & 0o777 == 0o755


def test_stopped_shadows_no_longer_report_active_or_accept_turns(daemon, monkeypatch, tmp_path):
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    for flag in (COMPETENCE, PSR):
        monkeypatch.setenv(flag, "1")
    assert daemon._competence_shadow_pre_turn("before", FEATURES)
    started = threading.Event()
    with patch.object(
        CausalPSRShadowObserver, "ingest_receipt", side_effect=lambda row: started.set()
    ):
        daemon._observe_execution_receipt_shadow(receipt(1))
        assert started.wait(5)
    probes = daemon._body_schema_payload()["daemon_probes"]
    assert probes["competence_shadow"] and probes["causal_psr_shadow"]
    daemon._close_organism_shadows()
    assert not daemon._causal_psr_worker.is_alive()
    probes = daemon._body_schema_payload()["daemon_probes"]
    assert not probes["competence_shadow"] and not probes["causal_psr_shadow"]
    assert daemon._competence_shadow_pre_turn("after", FEATURES) is None
    assert len(_shadow_rows(tmp_path)) == 1


@pytest.mark.parametrize("draft", ["", 'TOOL_CALL: {"action":"unknown","params":{}}'])
def test_empty_and_discarded_drafts_never_earn_mechanical_success(
    live8, monkeypatch, tmp_path, draft
):
    d, chat, *_ = live8
    monkeypatch.setenv(COMPETENCE, "1")
    chat.return_value = _reply7(draft)
    try:
        assert d._reason(_SNAP8) in ("(empty response)", None)
        assert [row[1] for row in _shadow_rows(tmp_path)] == [None]
    finally:
        d._close_organism_shadows()


def test_unknown_finish_abstains_and_storage_failure_cannot_change_result(
    live8, monkeypatch, tmp_path
):
    d, chat, *_ = live8
    monkeypatch.setenv(COMPETENCE, "1")
    chat.return_value = _reply7("fixture", None)
    d.memory.format_for_prompt_with_receipt.return_value = (
        "",
        {"delivered_ids": ["a", "a"], "trimmed_ids": ["b", "c"]},
    )
    try:
        assert d._reason(_SNAP8) == "fixture"
        (only,) = _shadow_rows(tmp_path)
        assert only[1] is None
        aperture = json.loads(only[2])["features"]["aperture"]
        assert (aperture["observed_count"], aperture["total_count"]) == (1, 3)
        d._competence_shadow_bridge.pre_turn = Mock(side_effect=OSError("private"))
        assert d._reason(_SNAP8) == "fixture"
        assert _shadow_rows(tmp_path) == [only]
    finally:
        d._close_organism_shadows()


@pytest.mark.parametrize("backend_failed", [False, True])
def test_truncation_is_an_error_but_transport_failure_is_unscored(
    live8, monkeypatch, tmp_path, backend_failed
):
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

    monkeypatch.setenv(COMPETENCE, "1")
    d, chat, *_ = live8
    if backend_failed:
        chat.side_effect = ValueError("fixture transport failure")
    else:
        chat.side_effect = [_reply7("cut", "length"), _reply7("complete")]
    observed = []
    score = CompetenceShadowBridge.observe_mechanical

    def capture(bridge, turn_id, outcome):
        observed.append(outcome.error)
        return score(bridge, turn_id, outcome)

    monkeypatch.setattr(CompetenceShadowBridge, "observe_mechanical", capture)
    try:
        d._reason(_SNAP8)
        assert observed == ([None] if backend_failed else [True])
        assert len(_shadow_rows(tmp_path)) == (1 if backend_failed else 2)
    finally:
        d._close_organism_shadows()


def test_native_persisted_receipt_reaches_shadow_without_steering(daemon, engine, monkeypatch):
    from core.actions import action_engine as ae
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    monkeypatch.setenv(PSR, "1")
    primary = Mock(prepare_after_gates=True)
    primary.planner_packet.return_value = "existing packet"
    engine.technical_experience = primary
    daemon.actions = engine
    daemon._bind_execution_receipt_shadow()
    assert not hasattr(daemon, "_causal_psr_shadow_observer")
    assert engine.technical_experience.planner_packet() == "existing packet"
    assert engine.technical_experience.prepare_after_gates is True
    write = Mock(return_value=False)
    monkeypatch.setattr(ae, "_record_execution_receipt", write)
    called = threading.Event()
    real_ingest = CausalPSRShadowObserver.ingest_receipt

    def ingest(observer, row):
        event = real_ingest(observer, row)
        called.set()
        return event

    monkeypatch.setattr(CausalPSRShadowObserver, "ingest_receipt", ingest)
    for index in (1, 2):
        write.return_value = index == 2
        engine._receipt(
            f"{index:032x}",
            "read_file",
            {},
            0,
            1.0,
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            output="private",
        )
    assert called.wait(5)
    assert primary.observe.call_count == 2
    primary.observe.assert_called_with(write.call_args.args[0], persisted=True)
    observer = daemon._causal_psr_shadow_observer
    assert not observer.live_control and not observer.live_influence
    assert list(observer._receipts) == [f"{2:032x}"]
    assert observer._receipts[f"{2:032x}"].transition is None
    assert "private" not in str(observer._rows)
    monkeypatch.setenv(PSR, "0")
    daemon._observe_execution_receipt_shadow(receipt(3))
    assert len(observer._receipts) == 1


def test_only_authenticated_new_jetson_impulses_reach_serial_shadow(aurora, monkeypatch):
    from core.body.jetson_physiology import sign_report
    from core.body.jetson_physiology_store import JetsonPhysiologyStore
    from core.memory.reconsolidation_graph import utc_nanoseconds
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    app, d = aurora
    client = app.test_client()
    monkeypatch.setenv(INNOVATION, "1")
    off = client.post(ROUTE, json=signed())
    assert off.json == {"ok": True, "seq": 1}
    assert not hasattr(d, "_causal_psr_shadow_observer")
    monkeypatch.setenv(PSR, "1")
    assert client.post(ROUTE, json=sign_report(report(), KEY)).status_code == 200
    assert client.post(ROUTE, json=signed(2, key=KEY[::-1])).status_code == 401
    assert client.post(ROUTE, json=signed()).status_code == 409
    pulse = signed(2)
    called = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    real_ingest = CausalPSRShadowObserver.ingest_impulse
    seen = []

    def ingest(observer, cue, **kwargs):
        called.set()
        try:
            assert release.wait(5)
            seen.append(real_ingest(observer, cue, **kwargs))
        finally:
            finished.set()

    monkeypatch.setattr(CausalPSRShadowObserver, "ingest_impulse", ingest)
    try:
        accepted = client.post(ROUTE, json=pulse)
        assert accepted.status_code == off.status_code == 200
        assert accepted.json == {"ok": True, "seq": 2}
        assert called.wait(5) and not finished.is_set()
        release.set()
        assert finished.wait(5)
        (event,) = seen
        assert (event.label, event.delta) == (pulse["event_kind"], pulse["joint_innovation"])
        latest = JetsonPhysiologyStore().recent_innovation_cues(limit=1)[0]
        assert latest["seq"] == pulse["seq"]
        assert event.timestamp_ns == utc_nanoseconds(latest["received_at"])
        assert not event.live_control and not event.live_influence
        observer = d._causal_psr_shadow_observer
        assert not observer.live_influence
        with pytest.raises(ValueError, match="unauthenticated"):
            real_ingest(
                observer,
                dict(
                    provenance="SENSED",
                    label="untrusted",
                    timestamp_s=1,
                    delta=1.0,
                    web_tainted=False,
                ),
            )
        assert client.post(ROUTE, json=pulse).status_code == 409
        probes = client.get("/operator/body_schema").json["daemon_probes"]
        assert probes["causal_psr_shadow"] and not probes["competence_shadow"]
    finally:
        release.set()
        d._close_organism_shadows()
    assert len(seen) == 1


def test_jetson_crashed_observer_never_changes_acknowledgement(aurora, monkeypatch):
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    app, d = aurora
    monkeypatch.setenv(INNOVATION, "1")
    monkeypatch.setenv(PSR, "1")
    invoked = threading.Event()

    def fail(*args, **kwargs):
        invoked.set()
        raise RuntimeError("private")

    monkeypatch.setattr(CausalPSRShadowObserver, "ingest_impulse", fail)
    try:
        response = app.test_client().post(ROUTE, json=signed())
        assert response.status_code == 200 and response.json == {"ok": True, "seq": 1}
        assert invoked.wait(5)
    finally:
        d._close_organism_shadows()


@pytest.mark.parametrize("quiet", [True, False])
def test_watchdog_checks_prose_but_skips_typed_quiet_reads(wake, isolated, quiet):
    d, *_ = wake
    text = "same payload for both outcomes"
    d._run_reasoning_turn = Mock(return_value=isolated._QuietLocalRead(text) if quiet else text)
    check = d._metacognitive_watchdog.observe_tokens = Mock()
    with pytest.raises(_Boundary):
        d._loop()
    d._run_reasoning_turn.assert_called_once()
    if quiet:
        check.assert_not_called()
    else:
        check.assert_called_once_with(text.split(), per_turn=True)
