# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Process-local evidence, serialized PSR restore and dormant user units."""

from datetime import datetime
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from core.body.live_schema_witness import DEFAULT_SPECS
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from tests.test_causal_psr_shadow_observer import EPOCH, cue, receipt
from tests.test_curiosity_exploration import (
    anchored as anchored,
    cycle as cycle,
    http as http,
    isolate_duration_log as isolate_duration_log,
    search,
    store as store,
    URL,
)
from tests.test_w5_daemon_organism_wiring import (
    PSR,
    _Boundary,
    _reply7,
    aurora as aurora,
    configured as configured,
    daemon as daemon,
    engine as engine,
    isolated as isolated,
    live8 as live8,
    wake as wake,
)

ACTIVE = "ACTIVE_CLOSED_LOOP"
SHADOW = "SHADOW_ONLY"
UNKNOWN = "UNKNOWN_UNOBSERVED"
PARKED = "FLAG_PARKED"
ABSENT = "RUNTIME_UNWIRED"
PAUSED = "S7_PAUSED"
ROUTE = "/operator/causal_psr"
CHECKPOINT = Path(".organism_shadow/causal_psr_shadow.ckpt")


def states(d):
    body = d._body_schema_payload()
    assert body["live_influence"] is False
    assert sum(body["counts"].values()) == 14
    return {row["name"]: row["state"] for row in body["organs"]}


def test_schema_all_fourteen_gates_and_current_consumption(daemon, monkeypatch):
    for flag in (
        "MAEZ_PLASTIC_BODY_ENABLED",
        "MAEZ_LEDGER_WRITES",
        "MAEZ_TRANSITION_LEARNER_ENABLED",
        "MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE",
        "MAEZ_S1_PHASE_TRUTH",
        "MAEZ_JETSON_PHYSIOLOGY_SHADOW",
        "MAEZ_LEDGER_COMMITS_PAUSED",
        "S7_LIVE_WEBAUTHN_CEREMONY",
    ):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("MAEZ_RECALL_RANKER_LIVE", "0")
    sample = NS(is_control=False)
    organ = NS(
        neuromodulator=object(),
        organ_forge=object(),
        _prev_cortex_feedback=(NS(valid=True), sample, 1.3),
    )
    episode = "a" * 32
    posture = NS(
        _closed=False,
        _state=NS(episode_id=episode),
        _last=NS(control=False, episode_id=episode, reasoning_drive=0.4, surface="daemon_cycle"),
    )
    modules = {
        "bridge": NS(_LIVE_ORGAN=organ),
        "reasoning_posture": NS(_LIVE=posture),
        "body_regulator": NS(_LIVE=NS(_closed=False, _snapshot={"mode": "policy"})),
        "attention_controller": NS(_LIVE_CONTROLLER=object()),
        "transition_learner": NS(_LIVE_LEARNER=None),
        "recall_ranker": NS(_LIVE_RANKER=NS(_shadow_calls=1)),
        "placenta_core": NS(),
    }
    for key, module in modules.items():
        monkeypatch.setitem(sys.modules, "core.plastic." + key, module)
    monkeypatch.setitem(
        sys.modules, "core.evolution.drive_driven_curiosity", NS(_REGISTERED_PRODUCERS={})
    )
    monkeypatch.setitem(sys.modules, "core.ledger.owner", NS(_writer=None))
    daemon.running = True
    daemon._jetson_store_available = True
    daemon.actions = NS()
    assert states(daemon) == {
        "consequence_recall_ranker": SHADOW,
        "transition_learner": ABSENT,
        "attention_controller": UNKNOWN,
        "reasoning_posture": ACTIVE,
        "body_regulator": UNKNOWN,
        "neuromodulator": ACTIVE,
        "organ_forge": UNKNOWN,
        "memory_lens_workbench": ABSENT,
        "jetson_witness": SHADOW,
        "ledger_writes": PAUSED,
        "dormancy_gate": PAUSED,
        "s7_ceremony": UNKNOWN,
        "drive_driven_curiosity": ABSENT,
        "placenta_lookahead": UNKNOWN,
    }
    sample.is_control = True
    posture._last.control = True
    monkeypatch.setenv("MAEZ_RECALL_RANKER_LIVE", "1")
    monkeypatch.setenv("S7_LIVE_WEBAUTHN_CEREMONY", "0")
    after = states(daemon)
    assert after["s7_ceremony"] == PARKED
    assert after["neuromodulator"] == after["reasoning_posture"] == UNKNOWN
    assert after["consequence_recall_ranker"] == UNKNOWN
    sample.is_control = False
    monkeypatch.setenv("MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE", "0")
    assert states(daemon)["neuromodulator"] != ACTIVE
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    assert states(daemon)["neuromodulator"] == PARKED


def test_regulator_requires_policy_interval_consumed_by_this_daemon(daemon, monkeypatch):
    from core.plastic import body_regulator

    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    action = NS(target_cycle_s=23.0)
    reg = NS(
        _closed=False,
        _snapshot=dict(mode="policy", target_cycle_s=23.0),
        _pending=(1, None, action, None, None),
        regulate=Mock(return_value=action),
    )
    monkeypatch.setattr(body_regulator, "_LIVE", reg)
    daemon._body_regulator = reg
    daemon._regulation_organ = object()
    daemon._publish_presence = daemon._presence_sensory = Mock()
    daemon.running = True
    assert states(daemon)["body_regulator"] == UNKNOWN
    daemon._pace_body_cycle(time.monotonic() - 70, 30, None)
    assert states(daemon)["body_regulator"] == UNKNOWN
    with patch("time.sleep", side_effect=_Boundary), pytest.raises(_Boundary):
        daemon._pace_body_cycle(time.monotonic(), 30, None)
    assert states(daemon)["body_regulator"] == ACTIVE
    daemon.watchdog_state = "safe_standby"
    assert states(daemon)["body_regulator"] == UNKNOWN
    daemon.watchdog_state = "observing"
    reg._snapshot = dict(mode="control", target_cycle_s=23.0)
    with patch("time.sleep", side_effect=_Boundary), pytest.raises(_Boundary):
        daemon._pace_body_cycle(time.monotonic(), 30, None)
    assert states(daemon)["body_regulator"] == UNKNOWN
    reg._closed = True
    assert states(daemon)["body_regulator"] == ABSENT


def test_attention_requires_actual_wake_and_same_controller(wake, monkeypatch):
    from core.plastic import attention_controller

    d, chat, _, controller, *_ = wake
    monkeypatch.setattr(attention_controller, "_LIVE_CONTROLLER", controller)
    assert states(d)["attention_controller"] == UNKNOWN
    chat.return_value = _reply7("done")
    with pytest.raises(_Boundary):
        d._loop()
    assert states(d)["attention_controller"] == ACTIVE
    d.watchdog_state = "safe_standby"
    assert states(d)["attention_controller"] == UNKNOWN
    d.watchdog_state = "observing"
    monkeypatch.setattr(attention_controller, "_LIVE_CONTROLLER", object())
    assert states(d)["attention_controller"] == UNKNOWN


def test_self_diagnostic_passive_and_independent_of_operator_delta(daemon, engine, monkeypatch):
    from core.plastic import bridge, transition_learner

    engine.daemon = daemon
    daemon.actions = engine
    monkeypatch.setenv("MAEZ_JETSON_PHYSIOLOGY_SHADOW", "1")
    assert states(daemon)["memory_lens_workbench"] == UNKNOWN
    daemon._jetson_store_available = True
    factory = Mock(side_effect=AssertionError("must not wake any organ"))
    monkeypatch.setattr(bridge, "live_plastic_active", factory)
    monkeypatch.setattr(transition_learner, "live_transition_learner_active", factory)
    result = engine._execute_action(
        "self_diagnostic", {"component": "body_schema"}, "inspect", tier=0
    )
    assert result.success and len(result.output) <= PLANNER_EVIDENCE_BUDGET
    view = json.loads(result.output)
    assert view["component"] == "body_schema" and view["live_influence"] is False
    assert view["organs"]["jetson_witness"] == SHADOW
    assert "jetson_witness" in daemon._body_schema_payload()["changed_organs"]
    assert view["organs"] == states(daemon)
    factory.assert_not_called()
    engine.daemon = None
    assert set(json.loads(engine._do_self_diagnostic("body_schema"))["organs"]) == {
        spec.organ_id for spec in DEFAULT_SPECS
    }
    assert "body_schema" in json.loads(engine._do_self_diagnostic())


def test_lens_requires_observation_beyond_registration(daemon, engine):
    daemon.actions = engine
    assert states(daemon)["memory_lens_workbench"] == UNKNOWN
    assert engine.memory_lens(operation="status").success
    assert states(daemon)["memory_lens_workbench"] == SHADOW


def test_psr_off_no_disk_and_on_content_free(aurora, tmp_path, monkeypatch):
    app, d = aurora
    client = app.test_client()
    with patch("core.infra.paths.data_dir", side_effect=AssertionError) as disk:
        response = client.get(ROUTE)
        assert response.status_code == 200 and response.json["enabled"] is False
        disk.assert_not_called()
    assert not hasattr(d, "_causal_psr_queue")
    monkeypatch.setenv(PSR, "1")
    assert client.get(ROUTE).json == dict(
        enabled=True,
        live_control=False,
        live_influence=False,
        receipts_ingested=0,
        impulses_ingested=0,
        fitted=False,
        graph_digest=None,
        checkpoint_exists=False,
        checkpoint_saved_count=0,
        last_checkpoint_utc=None,
    )
    assert not (tmp_path / CHECKPOINT.parent).exists()
    assert not hasattr(d, "_causal_psr_shadow_observer")


def test_batch_atomic_replace_and_reopen(aurora, tmp_path, monkeypatch):
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    app, d = aurora
    monkeypatch.setenv(PSR, "1")
    target = tmp_path / CHECKPOINT
    client = app.test_client()
    try:
        for i in range(24):
            d._observe_execution_receipt_shadow(receipt(i + 1))
        d._observe_execution_receipt_shadow(receipt(1))
        d._enqueue_causal_shadow("jetson", {})
        d._causal_psr_queue.join()
        assert not target.exists()
        d._enqueue_causal_shadow("jetson", cue(EPOCH))
        d._causal_psr_queue.join()
        assert target.is_file()
        assert target.parent.stat().st_mode & 0o777 == 0o700
        assert target.stat().st_mode & 0o777 == 0o600
        first = target.stat().st_ino
        status = client.get(ROUTE).json
        assert status["checkpoint_exists"] and status["checkpoint_saved_count"] == 1
        assert (status["receipts_ingested"], status["impulses_ingested"]) == (24, 1)
        assert (
            datetime.fromisoformat(status["last_checkpoint_utc"]).utcoffset().total_seconds() == 0
        )
        assert not any(s in str(status) for s in ("private", "thermal_spike", "workshop_exec"))
        for i in range(25, 30):
            d._observe_execution_receipt_shadow(receipt(i))
    finally:
        d._close_organism_shadows()
    assert not d._causal_psr_worker.is_alive()
    assert target.stat().st_ino != first
    assert client.get(ROUTE).json["checkpoint_saved_count"] == 2
    reopened = type(d).__new__(type(d))
    try:
        reopened._enqueue_causal_shadow("jetson", cue(EPOCH + 1))
        reopened._observe_execution_receipt_shadow(receipt(1))
        reopened._causal_psr_queue.join()
        watch = reopened._causal_psr_shadow_observer
        assert len(watch._receipts) == 29 and len(watch._impulses) == 2
        with pytest.raises(ValueError, match="unauthenticated"):
            watch.ingest_impulse(cue(EPOCH + 2))
    finally:
        reopened._close_organism_shadows()
    assert len(CausalPSRShadowObserver.load_checkpoint(target)._impulses) == 2
    assert list(target.parent.iterdir()) == [target]


def test_corrupt_checkpoint_and_failed_replace_keep_old_bytes(
    daemon, monkeypatch, tmp_path, caplog
):
    monkeypatch.setenv(PSR, "1")
    target = tmp_path / CHECKPOINT
    target.parent.mkdir(mode=0o700)
    target.write_bytes(b"corrupt")
    with patch("os.replace", side_effect=OSError("private failure")) as replace:
        daemon._observe_execution_receipt_shadow(receipt(1))
        daemon._close_organism_shadows()
        replace.assert_called_once()
    assert len(daemon._causal_psr_shadow_observer._receipts) == 1
    assert target.read_bytes() == b"corrupt" and list(target.parent.iterdir()) == [target]
    assert "checkpoint" in caplog.text.lower() and "private failure" not in caplog.text


def test_nonprivate_directory_does_not_prevent_ingestion(daemon, monkeypatch, tmp_path):
    monkeypatch.setenv(PSR, "1")
    directory = tmp_path / CHECKPOINT.parent
    directory.mkdir()
    directory.chmod(0o755)
    daemon._observe_execution_receipt_shadow(receipt(1))
    daemon._close_organism_shadows()
    assert len(daemon._causal_psr_shadow_observer._receipts) == 1
    assert not list(directory.iterdir()) and directory.stat().st_mode & 0o777 == 0o755


def test_idle_user_units_and_distinct_reports(tmp_path):
    service, timer = [
        Path("scripts/maez-idle-consolidation." + suffix).absolute()
        for suffix in ("service", "timer")
    ]
    unit = service.read_text()
    assert "User=" not in unit and "Group=" not in unit
    assert {
        "Type=oneshot",
        "Nice=15",
        "CPUAffinity=0-3 10-31",
        "Environment=CUDA_VISIBLE_DEVICES=",
        "Environment=OMP_NUM_THREADS=1",
        "Environment=MKL_NUM_THREADS=1",
        "Environment=OPENBLAS_NUM_THREADS=1",
        "Environment=LD_LIBRARY_PATH=/home/rohit/maez/vendor/sqlite/lib",
    } <= set(unit.splitlines())
    assert {
        "OnCalendar=*-*-* 04:45:00",
        "Persistent=false",
        "Unit=" + service.name,
        "WantedBy=timers.target",
    } <= set(timer.read_text().splitlines())
    subprocess.run(["systemd-analyze", "--user", "verify", service, timer], check=True)
    # Run the shell and real CLI against an empty private export. Remap
    # only the deployment root, interpreter and systemd percent escapes.
    home = tmp_path / "home"
    root = home / "maez"
    root.mkdir(parents=True)
    command = unit.replace("\\\n", " ").split("ExecStart=:", 1)[1].splitlines()[0]
    command = command.replace("/home/rohit", str(home)).replace(
        str(root / ".venv/bin/python"), sys.executable
    )
    argv = shlex.split(command.replace("%%", "%"))
    env = dict(
        os.environ,
        HOME=str(home),
        PYTHONPATH=str(Path.cwd()),
        MAEZ_HOME=str(root),
        MAEZ_DATA=str(root),
        PYTHONDONTWRITEBYTECODE="1",
    )
    for _ in range(2):
        subprocess.run(argv, check=True, cwd=root, env=env, umask=0o077, timeout=60)
    reports = list(root.glob(".organism_shadow/idle_consolidation/*/consolidation_receipt.json"))
    assert len(reports) == 2
    for report in reports:
        assert json.loads(report.read_text())["live_influence"] is False
        assert report.with_name("consolidation_summary.md").is_file()
    assert list(home.iterdir()) == [root]
    failed = [arg.replace(sys.executable, "/bin/false") for arg in argv]
    assert subprocess.run(failed, cwd=root, env=env, umask=0o077).returncode != 0
    assert list(home.iterdir()) == [root]


def test_shadow_prediction_matches_published_learner(daemon, engine, monkeypatch):
    from core.plastic import transition_learner, senses

    monkeypatch.setenv("MAEZ_TRANSITION_LEARNER_ENABLED", "1")
    monkeypatch.setenv("MAEZ_LIVED_PRIORS_IN_PROMPT", "0")
    monkeypatch.setattr(senses, "sense_body", lambda **kw: NS(to_vector=lambda: []))
    learner = NS(
        predict_before_action=lambda **kw: NS(**kw, recorded_mono_ns=time.monotonic_ns()),
        record_outcome_and_learn=Mock(),
    )
    monkeypatch.setattr(transition_learner, "_LIVE_LEARNER", learner)
    monkeypatch.setattr(transition_learner, "get_live_transition_learner", lambda: learner)
    daemon.actions = engine
    assert states(daemon)["transition_learner"] == UNKNOWN
    assert engine._execute_action("self_diagnostic", {"component": "memory"}, "", tier=0).success
    assert states(daemon)["transition_learner"] == SHADOW
    monkeypatch.setattr(transition_learner, "_LIVE_LEARNER", object())
    assert states(daemon)["transition_learner"] == UNKNOWN


def test_s7_and_dormancy_observe_registration_without_invocation(daemon, isolated, monkeypatch):
    monkeypatch.setenv("S7_LIVE_WEBAUTHN_CEREMONY", "1")
    monkeypatch.setattr(isolated, "S7LocalWebAuthnCeremonyService", None)
    assert states(daemon)["s7_ceremony"] == ABSENT
    monkeypatch.setenv("S7_LIVE_WEBAUTHN_CEREMONY", "0")
    monkeypatch.setattr(isolated, "_run_dormancy_two_clause", None)
    assert states(daemon)["dormancy_gate"] == ABSENT


def test_full_inbox_shutdown_still_flushes(daemon, monkeypatch, tmp_path):
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    monkeypatch.setenv(PSR, "1")
    opened = threading.Event()
    release = threading.Event()
    original = daemon._open_causal_shadow

    def slow_open(verify):
        opened.set()
        assert release.wait(10)
        return original(verify)

    daemon._open_causal_shadow = slow_open
    daemon._observe_execution_receipt_shadow(receipt(1))
    assert opened.wait(5)
    inbox = daemon._causal_psr_queue
    try:
        for i in range(2, 66):
            daemon._observe_execution_receipt_shadow(receipt(i))
        assert inbox.qsize() == 64
        # Simulate a disk stall lasting longer than the bounded close.
        with (
            patch.object(daemon._causal_psr_worker, "join"),
            patch.object(
                inbox,
                "put",
                side_effect=lambda item, **kw: type(inbox).put(inbox, item, block=False),
            ),
        ):
            daemon._close_organism_shadows()
    finally:
        release.set()
    daemon._causal_psr_worker.join(2)
    if daemon._causal_psr_worker.is_alive():
        inbox.put_nowait(None)
        daemon._causal_psr_worker.join(2)
        pytest.fail("worker lost its shutdown signal")
    assert len(CausalPSRShadowObserver.load_checkpoint(tmp_path / CHECKPOINT)._receipts) == 65


def test_curiosity_requires_successful_linked_observation_and_live_gate(cycle, http, monkeypatch):
    monkeypatch.setenv("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED", "1")
    d, _, wid, _, run = cycle
    http.reply(data={"results": [{"title": "Reef survey", "url": URL, "content": "Field notes"}]})
    run(search(wid), "done")
    assert d._last_cycle_tool_summary.get("curiosity_session_id")
    assert states(d)["drive_driven_curiosity"] == ACTIVE
    monkeypatch.setenv("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED", "0")
    assert states(d)["drive_driven_curiosity"] == UNKNOWN


def test_ledger_success_is_shadow_and_bound_to_open_writer(isolated, monkeypatch):
    from core.ledger import owner
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    d = helper._build_daemon_for_handle_message()
    writer = NS(_conn=object(), _owner_latch_fd=7)
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "1")
    monkeypatch.setenv("MAEZ_LEDGER_OWNER_PID", str(os.getpid()))
    monkeypatch.setenv("MAEZ_LEDGER_COMMITS_PAUSED", "0")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(owner, "_writer", writer)
    assert states(d)["ledger_writes"] == UNKNOWN
    with (
        helper._handle_message_mock_stack(isolated, {}),
        patch("core.ledger.writer.try_write_turn", return_value="turn"),
        patch("core.ledger.model_reply_persistence.persist_model_reply"),
    ):
        d.handle_message("How was the night?", source="web", temporal_packet="NOW")
    assert states(d)["ledger_writes"] == SHADOW
    writer._conn = None
    assert states(d)["ledger_writes"] == ABSENT


def test_operator_reads_worker_snapshot_of_restored_graph(aurora, tmp_path, monkeypatch):
    from core.plastic.causal_psr_shadow_observer import CausalPSRShadowObserver

    app, d = aurora
    monkeypatch.setenv(PSR, "1")
    target = tmp_path / CHECKPOINT
    target.parent.mkdir(mode=0o700)
    seed = CausalPSRShadowObserver()
    seed.ingest_receipt(receipt(1))
    seed.fit(start_s=EPOCH, end_s=EPOCH + 120)
    seed.save_checkpoint(target)
    digest = seed.graph.graph_digest
    try:
        d._enqueue_causal_shadow("jetson", cue(EPOCH + 150))
        d._causal_psr_queue.join()
        # Host calls into the observer belong exclusively to the FIFO worker.
        with patch.object(
            CausalPSRShadowObserver, "graph", property(lambda _: pytest.fail("HTTP read"))
        ):
            response = app.test_client().get(ROUTE)
        status = response.json
        assert status["fitted"] is True and status["graph_digest"] == digest
        assert status["receipts_ingested"] == status["impulses_ingested"] == 1
        assert status["last_checkpoint_utc"] and status["checkpoint_saved_count"] == 0
    finally:
        d._close_organism_shadows()
