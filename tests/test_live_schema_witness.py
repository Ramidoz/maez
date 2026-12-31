"""Offline contracts for the process-local body-schema witness."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns
from types import ModuleType, SimpleNamespace

import pytest


RANKER = "consequence_recall_ranker"
LENS = "memory_lens_workbench"
PLASTIC = "MAEZ_PLASTIC_BODY_ENABLED"
LIVE = "MAEZ_RECALL_RANKER_LIVE"
S7 = "S7_LIVE_WEBAUTHN_CEREMONY"
WRITES = "MAEZ_LEDGER_WRITES"
PAUSE = "MAEZ_LEDGER_COMMITS_PAUSED"


def _api():
    # The child must install its audit hook *before* importing the witness.
    from core.body import live_schema_witness

    root = Path(__file__).resolve().parents[1]
    assert Path(live_schema_witness.__file__).resolve() == root / "core/body/live_schema_witness.py"
    return live_schema_witness


def _module(monkeypatch, name, **fields):
    module = ModuleType(name)
    vars(module).update(fields)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _broken():
    raise RuntimeError("private diagnostic must not appear")


def test_taxonomy_probes_and_exact_claim_matrix():
    api = _api()
    state, evidence, spec = api.OrganWiringState, api.ProbeEvidence, api.OrganProbeSpec
    cases = {
        "applied": state.ACTIVE_CLOSED_LOOP,
        "recording": state.SHADOW_ONLY,
        "off": state.FLAG_PARKED,
        "absent": state.RUNTIME_UNWIRED,
        "veto": state.S7_PAUSED,
        "broken": state.UNKNOWN_UNOBSERVED,
    }
    assert len(state) == len(cases)
    specs = (
        spec("applied", lambda: evidence(registered=True, steering=True)),
        spec("recording", lambda: evidence(registered=True, steering=False, shadow=True)),
        spec("off", lambda: evidence(registered=True), enabled=lambda env: env["FLAG"] == "1"),
        spec("absent", lambda: evidence(registered=False)),
        spec("veto", lambda: evidence(registered=True, steering=True, paused=True)),
        spec("broken", _broken),
    )
    snapshot = api.LiveBodySchemaWitness(env={"FLAG": "0"}, specs=specs).snapshot()
    assert snapshot.states == cases
    assert "private" not in repr(snapshot)
    for organ, actual in cases.items():
        for claim in state:
            assert api.verify_organ_claim(snapshot, organ, claim) is (claim == actual)
            assert api.verify_organ_claim(snapshot, organ, claim.value) is (claim == actual)
    assert not api.verify_organ_claim(snapshot, "missing", state.ACTIVE_CLOSED_LOOP)
    assert not api.verify_organ_claim(snapshot, "applied", "ACTIVE")


def test_unobserved_malformed_or_conflicting_evidence_cannot_become_active():
    api = _api()
    e = api.ProbeEvidence
    specs = [
        api.OrganProbeSpec("bad_flag", lambda: e(True, True), enabled=lambda env: "0"),
        api.OrganProbeSpec("bad_gate", lambda: e(True, True), paused=lambda env: _broken()),
    ]
    for i, value in enumerate(
        (
            None,
            True,
            e(),
            e(True),
            e(steering=True),
            e(False, True),
            e(True, "0"),
            e(True, True, paused=0),
            e(True, True, shadow_slots=-1),
            e(True, shadow_slots=True),
            e(True, True, shadow_slots=10**5000),
        )
    ):
        specs.append(api.OrganProbeSpec(f"case_{i}", lambda value=value: value))
    snap = api.LiveBodySchemaWitness(env={}, specs=specs).snapshot()
    assert set(snap.states.values()) == {api.OrganWiringState.UNKNOWN_UNOBSERVED}


def test_specs_reject_duplicate_or_multiline_names_and_unknown_overrides():
    api = _api()
    spec = api.OrganProbeSpec("a")
    with pytest.raises(ValueError):
        api.LiveBodySchemaWitness(env={}, specs=[spec, spec])
    with pytest.raises(ValueError):
        api.LiveBodySchemaWitness(env={}, specs=[api.OrganProbeSpec("a\nb")])
    with pytest.raises(ValueError):
        api.LiveBodySchemaWitness(env={}, specs=[spec], probes={"typo": _broken})


def test_first_observation_then_only_the_changed_flag_or_singleton(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    env = {PLASTIC: "0", LIVE: "0"}
    monkeypatch.setenv(LIVE, "1")
    module = _module(
        monkeypatch,
        "core.plastic.recall_ranker",
        _LIVE_RANKER=SimpleNamespace(
            _shadow_calls=1,
            total_updates=80,
            status_summary=_broken,
        ),
    )
    witness = api.LiveBodySchemaWitness(env=env)
    before = witness.snapshot()
    assert {
        RANKER,
        "transition_learner",
        "attention_controller",
        "reasoning_posture",
        "neuromodulator",
        "organ_forge",
        LENS,
        "jetson_witness",
        "ledger_writes",
        "dormancy_gate",
        "drive_driven_curiosity",
        "placenta_lookahead",
    } <= before.states.keys()
    assert before.states[RANKER] is state.FLAG_PARKED
    assert api.render_compact_table(before).splitlines() == [
        f"{key}: {before.states[key].value}" for key in sorted(before.states)
    ]
    assert api.diff_snapshots(before, witness.snapshot()) == {}
    assert api.render_compact_table(witness.snapshot(), prev=before) == ""

    env[PLASTIC] = " YES "
    enabled = witness.snapshot()
    assert enabled.states[RANKER] is state.SHADOW_ONLY
    assert not api.verify_organ_claim(enabled, RANKER, state.ACTIVE_CLOSED_LOOP)
    module._LIVE_RANKER = None
    after = witness.snapshot()
    assert api.diff_snapshots(enabled, after) == {
        RANKER: (state.SHADOW_ONLY, state.RUNTIME_UNWIRED)
    }
    assert api.render_compact_table(after, prev=enabled) == (
        "consequence_recall_ranker: SHADOW_ONLY -> RUNTIME_UNWIRED"
    )
    assert enabled.states[RANKER] is state.SHADOW_ONLY
    env["MAEZ_JETSON_PHYSIOLOGY_SHADOW"] = "on"
    assert api.render_compact_table(witness.snapshot(), prev=after) == (
        "jetson_witness: FLAG_PARKED -> UNKNOWN_UNOBSERVED"
    )


def test_ranker_flags_and_history_alone_never_prove_steering(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    env = {PLASTIC: "1"}
    ranker = SimpleNamespace(_shadow_calls=0, total_updates=100)
    _module(monkeypatch, "core.plastic.recall_ranker", _LIVE_RANKER=ranker)
    witness = api.LiveBodySchemaWitness(env=env)
    assert witness.snapshot().states[RANKER] is state.UNKNOWN_UNOBSERVED
    ranker._shadow_calls = 3
    assert witness.snapshot().states[RANKER] is state.SHADOW_ONLY
    env[LIVE] = "true"
    assert witness.snapshot().states[RANKER] is state.UNKNOWN_UNOBSERVED
    witness = api.LiveBodySchemaWitness(
        env=env, probes={RANKER: lambda: api.ProbeEvidence(registered=True, steering=True)}
    )
    assert witness.snapshot().states[RANKER] is state.ACTIVE_CLOSED_LOOP
    env[LIVE] = "0"
    assert not api.verify_organ_claim(witness.snapshot(), RANKER, state.ACTIVE_CLOSED_LOOP)
    env[PLASTIC] = "0"
    assert witness.snapshot().states[RANKER] is state.FLAG_PARKED


def test_process_defaults_and_distinct_paths_for_transition_feedback(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    transition = "transition_learner"
    main = sys.modules["__main__"]
    monkeypatch.setattr(main, "__file__", "maez_daemon.py")
    monkeypatch.setattr(sys, "argv", ["maez_daemon.py"])
    env = {"MAEZ_LIVED_PRIORS_IN_PROMPT": "0"}
    activity = api.ProbeEvidence(registered=True, shadow=True)
    witness = api.LiveBodySchemaWitness(env=env, probes={transition: lambda: activity})
    # Prompt priors are off, but transition calibration can feed neuromodulation.
    assert witness.snapshot().states[transition] is state.UNKNOWN_UNOBSERVED
    activity = api.ProbeEvidence(registered=True, steering=False, shadow=True)
    assert witness.snapshot().states[transition] is state.SHADOW_ONLY
    env["MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE"] = "true"  # Exact "1" required.
    activity = api.ProbeEvidence(registered=True, steering=True)
    assert witness.snapshot().states[transition] is state.UNKNOWN_UNOBSERVED
    env["MAEZ_LIVED_PRIORS_IN_PROMPT"] = " on "
    assert witness.snapshot().states[transition] is state.ACTIVE_CLOSED_LOOP
    main.__file__ = "web_interface.py"
    web = witness.snapshot()
    assert web.states[transition] is state.FLAG_PARKED
    assert web.organs[RANKER].enabled is True
    env["PYTEST_CURRENT_TEST"] = "case"
    assert witness.snapshot().states[RANKER] is state.FLAG_PARKED


def test_loaded_modules_only_no_factories_or_implicit_registration(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError

    env = {PLASTIC: "1", "MAEZ_TRANSITION_LEARNER_ENABLED": "1", "MAEZ_S1_PHASE_TRUTH": "1"}
    _module(
        monkeypatch,
        "core.plastic.transition_learner",
        _LIVE_LEARNER=SimpleNamespace(
            _total_scored=600,
            calibration_summary=forbidden,
        ),
        get_live_transition_learner=forbidden,
    )
    _module(
        monkeypatch,
        "core.plastic.attention_controller",
        _LIVE_CONTROLLER=None,
        get_live_attention_controller=forbidden,
    )
    _module(monkeypatch, "core.plastic.reasoning_posture", _LIVE=SimpleNamespace(_closed=True))
    _module(
        monkeypatch,
        "core.plastic.bridge",
        _LIVE_ORGAN=SimpleNamespace(
            neuromodulator=SimpleNamespace(total_bandit_updates=90),
            organ_forge=None,
        ),
        get_live_plastic_organ=forbidden,
        organ_forge_status=forbidden,
    )
    _module(monkeypatch, "core.evolution.drive_driven_curiosity", _REGISTERED_PRODUCERS={})
    _module(monkeypatch, "core.plastic.placenta_live_body", _ORGAN=object())
    monkeypatch.delitem(sys.modules, "core.plastic.placenta_core", raising=False)
    ranker = _module(monkeypatch, "core.plastic.recall_ranker", __getattr__=forbidden)
    witness = api.LiveBodySchemaWitness(env=env)
    snap = witness.snapshot()
    assert snap.states[RANKER] is state.UNKNOWN_UNOBSERVED  # Missing field, not a measured None.
    assert snap.states["transition_learner"] is state.UNKNOWN_UNOBSERVED  # Replayable scores.
    assert snap.states["neuromodulator"] is state.UNKNOWN_UNOBSERVED
    for name in (
        "attention_controller",
        "reasoning_posture",
        "organ_forge",
        "drive_driven_curiosity",
        "placenta_lookahead",
    ):
        assert snap.states[name] is state.RUNTIME_UNWIRED
    ranker._LIVE_RANKER = None
    _module(monkeypatch, "core.plastic.placenta_core", PlacentaMind=object())
    env["MAEZ_TRANSITION_LEARNER_ENABLED"] = "off"
    now = witness.snapshot()
    assert now.states[RANKER] is state.RUNTIME_UNWIRED
    assert now.states["placenta_lookahead"] is state.UNKNOWN_UNOBSERVED
    assert now.states["transition_learner"] is state.FLAG_PARKED
    assert not calls


def test_published_regulator_target_alone_does_not_prove_use(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    allocation = object()
    controller = SimpleNamespace(_closed=False, _seq=7, _pending=(7, object(), allocation, [], []))
    organ = SimpleNamespace(_regulation_mode="policy", _allocation=object())
    _module(monkeypatch, "core.plastic.body_regulator", _LIVE=controller)
    _module(monkeypatch, "core.plastic.bridge", _LIVE_ORGAN=organ)
    witness = api.LiveBodySchemaWitness(env={PLASTIC: "1"})
    assert witness.snapshot().states["body_regulator"] is state.UNKNOWN_UNOBSERVED
    organ._allocation = allocation
    assert witness.snapshot().states["body_regulator"] is state.UNKNOWN_UNOBSERVED
    controller._closed = True
    assert witness.snapshot().states["body_regulator"] is state.RUNTIME_UNWIRED


def test_curiosity_counts_only_real_producer_registrations(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    key = "drive_driven_curiosity"
    entries = {1: SimpleNamespace(canary=True), 2: object()}
    _module(
        monkeypatch,
        "core.evolution.drive_driven_curiosity",
        _REGISTERED_PRODUCERS=entries,
        ProducerEntry=SimpleNamespace,
        ProducerSourceDeferred=object,
    )
    witness = api.LiveBodySchemaWitness(env={"MAEZ_S1_PHASE_TRUTH": "1"})
    assert witness.snapshot().states[key] is state.RUNTIME_UNWIRED
    entries[1].canary = "no"
    assert witness.snapshot().states[key] is state.UNKNOWN_UNOBSERVED
    entries[1].canary = False
    row = witness.snapshot().organs[key]
    assert row.evidence.registered is True
    assert row.state is state.UNKNOWN_UNOBSERVED
    # A valid first entry cannot vouch for the rest of the table.
    entries[2] = SimpleNamespace(canary=0)
    row = witness.snapshot().organs[key]
    assert row.evidence.registered is None
    assert row.state is state.UNKNOWN_UNOBSERVED


def test_curiosity_steering_requires_outcome_integrity():
    api = _api()
    key = "drive_driven_curiosity"
    env = {"MAEZ_S1_PHASE_TRUTH": "1"}
    witness = api.LiveBodySchemaWitness(
        env=env, probes={key: lambda: api.ProbeEvidence(registered=True, steering=True)}
    )
    assert witness.snapshot().states[key] is api.OrganWiringState.UNKNOWN_UNOBSERVED
    env["MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED"] = " YES "
    assert witness.snapshot().states[key] is api.OrganWiringState.ACTIVE_CLOSED_LOOP


@pytest.mark.parametrize("path", ["PLANNER", "BACKGROUND"])
def test_modulation_requires_a_writer_except_for_organ_gains(monkeypatch, path):
    api = _api()
    main = sys.modules["__main__"]
    monkeypatch.setattr(main, "__file__", "web_interface.py")
    env = {
        PLASTIC: "1",
        "MAEZ_TRANSITION_LEARNER_ENABLED": "1",
        "MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE": "0",
        f"MAEZ_NEUROMOD_{path}_ACTIVE": "1",
        "MAEZ_NEUROMOD_ALLOW_WRITER": "true",  # Only literal 1 opts in.
    }
    witness = api.LiveBodySchemaWitness(env=env)

    def allowed():
        rows = witness.snapshot().organs
        return rows["neuromodulator"].live_allowed, rows["transition_learner"].live_allowed

    assert allowed() == (False, False)
    env["MAEZ_NEUROMOD_ALLOW_WRITER"] = " 1 "
    assert allowed() == (True, True)
    del env["MAEZ_NEUROMOD_ALLOW_WRITER"]
    main.__file__ = "/fixture/daemon/maez_daemon.py"
    assert allowed() == (True, True)
    main.__file__ = "web_interface.py"
    env["MAEZ_NEUROMOD_ORGAN_GAINS_ACTIVE"] = "1"
    assert allowed() == (True, True)


def test_ledger_registration_ends_at_close_even_if_the_writer_remains(monkeypatch, tmp_path):
    from core.ledger.writer import LedgerWriter

    api = _api()
    monkeypatch.setenv(WRITES, "1")
    writer = LedgerWriter(str(tmp_path / "ledger.db"))
    owner = _module(monkeypatch, "core.ledger.owner", _writer=writer)
    witness = api.LiveBodySchemaWitness(env={WRITES: "1"})
    try:
        assert witness.snapshot().organs["ledger_writes"].evidence.registered is True
    finally:
        writer.close()
    assert witness.snapshot().states["ledger_writes"] is api.OrganWiringState.RUNTIME_UNWIRED
    for conn, fd in ((None, 0), (object(), None)):
        owner._writer = SimpleNamespace(_conn=conn, _owner_latch_fd=fd)
        assert witness.snapshot().organs["ledger_writes"].evidence.registered is False


def test_posture_requires_current_noncontrol_decision_joined_to_applied_feedback(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    episode = "ab" * 16
    decision = SimpleNamespace(
        episode_id=episode,
        control=False,
        surface="daemon_cycle",
        think=False,
        reasoning_drive=0.5,
    )
    projection = SimpleNamespace(episode_id="cd" * 16, seq=30)
    controller = SimpleNamespace(_closed=False, _last=decision, _state=projection)
    _module(monkeypatch, "core.plastic.reasoning_posture", _LIVE=controller)
    env = {PLASTIC: "1"}
    witness = api.LiveBodySchemaWitness(env=env)
    before = witness.snapshot()
    assert before.states["reasoning_posture"] is state.UNKNOWN_UNOBSERVED
    projection.episode_id = episode
    applied = witness.snapshot()
    assert applied.states["reasoning_posture"] is state.ACTIVE_CLOSED_LOOP
    assert episode not in repr(applied)
    assert api.render_compact_table(applied, prev=before) == (
        "reasoning_posture: UNKNOWN_UNOBSERVED -> ACTIVE_CLOSED_LOOP"
    )
    decision.control = True
    assert witness.snapshot().states["reasoning_posture"] is state.UNKNOWN_UNOBSERVED
    decision.control = False
    for forced in (0.0, 1.0):
        decision.reasoning_drive = forced
        assert witness.snapshot().states["reasoning_posture"] is state.UNKNOWN_UNOBSERVED
    decision.reasoning_drive = 0.5
    decision.surface = "owner_reply"
    assert witness.snapshot().states["reasoning_posture"] is state.UNKNOWN_UNOBSERVED
    decision.surface = "autonomous_explore"
    assert witness.snapshot().states["reasoning_posture"] is state.ACTIVE_CLOSED_LOOP
    controller._last = None
    assert witness.snapshot().states["reasoning_posture"] is state.UNKNOWN_UNOBSERVED
    controller._last = decision
    env[PLASTIC] = "off"
    assert witness.snapshot().states["reasoning_posture"] is state.FLAG_PARKED


def test_ledger_pause_s7_and_dormancy_stay_distinct(monkeypatch):
    api = _api()
    state = api.OrganWiringState
    _module(monkeypatch, "core.governance.dormancy_gate", two_clause=_broken, clause_a=_broken)
    env = {WRITES: "yes", PAUSE: "1", S7: "0"}
    witness = api.LiveBodySchemaWitness(
        env=env, probes={"ledger_writes": lambda: api.ProbeEvidence(registered=True, steering=True)}
    )
    first = witness.snapshot()
    assert first.states["ledger_writes"] is state.FLAG_PARKED
    assert first.states["dormancy_gate"] is state.UNKNOWN_UNOBSERVED
    assert first.states["s7_ceremony"] is state.FLAG_PARKED
    assert not first.organs["s7_ceremony"].evidence.paused
    env.update({WRITES: " TrUe ", PAUSE: "junk", S7: "On"})
    paused = witness.snapshot()
    assert paused.states["ledger_writes"] is state.S7_PAUSED
    assert paused.states["dormancy_gate"] is state.S7_PAUSED
    assert paused.states["s7_ceremony"] is state.UNKNOWN_UNOBSERVED
    env[PAUSE] = "off"
    assert witness.snapshot().states["ledger_writes"] is state.ACTIVE_CLOSED_LOOP
    gate = api.LiveBodySchemaWitness(
        env={},
        probes={
            "dormancy_gate": lambda: api.ProbeEvidence(paused=True),
        },
    )
    assert gate.snapshot().states["dormancy_gate"] is state.S7_PAUSED


def test_shadow_slots_are_bound_into_hash_but_count_churn_is_quiet():
    api = _api()
    state = api.OrganWiringState
    slots = 1
    probes = {
        LENS: lambda: api.ProbeEvidence(shadow_slots=slots),
        "jetson_witness": lambda: api.ProbeEvidence(registered=True, shadow=True),
    }
    env = {}
    witness = api.LiveBodySchemaWitness(env=env, probes=probes)
    parked = witness.snapshot()
    env["MAEZ_JETSON_PHYSIOLOGY_SHADOW"] = " yes "
    one = witness.snapshot()
    assert (
        api.render_compact_table(one, prev=parked) == "jetson_witness: FLAG_PARKED -> SHADOW_ONLY"
    )
    assert one.states[LENS] is one.states["jetson_witness"] is state.SHADOW_ONLY
    slots = 2
    two = witness.snapshot()
    assert two.snapshot_sha256 != one.snapshot_sha256
    assert api.render_compact_table(two, prev=one) == ""
    slots = 0
    assert witness.snapshot().states[LENS] is state.UNKNOWN_UNOBSERVED
    slots = 17
    assert witness.snapshot().states[LENS] is state.UNKNOWN_UNOBSERVED
    for key in probes:
        denied = api.LiveBodySchemaWitness(
            env=env, probes={key: lambda: api.ProbeEvidence(True, True)}
        )
        assert not api.verify_organ_claim(denied.snapshot(), key, state.ACTIVE_CLOSED_LOOP)


def test_snapshot_is_immutable_and_canonical_across_spec_order():
    api = _api()
    specs = (api.OrganProbeSpec("z"), api.OrganProbeSpec("a", _broken))
    a = api.LiveBodySchemaWitness(env={}, specs=specs).snapshot()
    b = api.LiveBodySchemaWitness(env={}, specs=reversed(specs)).snapshot()
    assert a.snapshot_sha256 == b.snapshot_sha256
    encoded = json.dumps(dict(a.organs), sort_keys=True, separators=(",", ":")).encode()
    assert a.snapshot_sha256 == hashlib.sha256(encoded).hexdigest()
    with pytest.raises(TypeError):
        a.organs["a"] = a.organs["z"]
    empty = api.LiveBodySchemaWitness(env={}, specs=[]).snapshot()
    assert api.render_compact_table(a, prev=empty) == api.render_compact_table(a)
    assert api.render_compact_table(empty, prev=a) == (
        "a: UNKNOWN_UNOBSERVED -> -\nz: UNKNOWN_UNOBSERVED -> -"
    )


def test_offline_process():
    """Inherit affinity and thread limits unless a test CPU mask is requested."""
    marker = "LIVE_SCHEMA_WITNESS_CHILD"
    if marker not in os.environ:
        mask = os.environ.get("MAEZ_TEST_CPU_MASK")
        prefix = ["taskset", "-c", mask] if mask else []
        result = subprocess.run(
            [
                *prefix,
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-s",
                "-p",
                "no:cacheprovider",
                f"{__file__}::test_offline_process",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env={
                **os.environ,
                marker: "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            },
            timeout=30,
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "p95_ns=" in result.stdout
        print(result.stdout.strip())
        return

    def forbidden(name):
        return "llm" in name.lower() or name.startswith(
            (
                "torch",
                "cuda",
                "cupy",
                "nvidia",
                "pynvml",
                "triton",
                "llama_cpp",
                "openai",
                "anthropic",
                "transformers",
                "core.routing",
                "core.brain",
                "core.plastic",
            )
        )

    assert not any(map(forbidden, sys.modules))
    assert "core.body.live_schema_witness" not in sys.modules
    violations = []
    sampling = False
    auditing = True

    def audit(event, args):
        if not auditing:
            return
        if event == "import":
            if not forbidden(args[0]):
                return
        elif event in {"open", "os.listdir", "os.scandir"}:
            parts = os.fsdecode(args[0]).split("/") if isinstance(args[0], (str, bytes)) else []
            if not sampling and not set(parts).intersection({"docs", "memory", "logs"}):
                if event != "open" or (parts and parts[-1].endswith((".py", ".pyc", ".so"))):
                    return
        elif event not in {
            "sqlite3.connect",
            "socket.connect",
            "subprocess.Popen",
            "os.mkdir",
            "os.remove",
            "os.rename",
            "os.putenv",
            "os.unsetenv",
        }:
            return
        violations.append(event)
        raise AssertionError(event)

    sys.addaudithook(audit)
    try:
        # Positive controls emit audit events only. No import or file access.
        for folder in ("docs", "memory", "logs"):
            with pytest.raises(AssertionError):
                sys.audit("open", f"{folder}/control.py", "r", 0)
        with pytest.raises(AssertionError):
            sys.audit("import", "torch", None, None, None, None)
        assert violations == ["open"] * 3 + ["import"]
        violations.clear()
        api = _api()
        sampling = True
        env = {
            PLASTIC: "1",
            LIVE: "0",
            WRITES: "1",
            S7: "1",  # Dormancy veto supplies the S7_PAUSED observation.
            "MAEZ_TRANSITION_LEARNER_ENABLED": "1",
            "MAEZ_S1_PHASE_TRUTH": "1",
        }
        probes = {
            LENS: lambda: api.ProbeEvidence(shadow_slots=2),
            "attention_controller": lambda: api.ProbeEvidence(registered=True, steering=True),
            "jetson_witness": lambda: api.ProbeEvidence(registered=True, shadow=True),
        }
        witness = api.LiveBodySchemaWitness(env=env, probes=probes)
        prev = witness.snapshot()
        assert api.render_compact_table(prev)
        assert set(prev.states.values()) == set(api.OrganWiringState)
        for key, state in prev.states.items():
            assert api.verify_organ_claim(prev, key, state)
        digests = {}
        times = []
        for i in range(1000):
            flag = env["MAEZ_JETSON_PHYSIOLOGY_SHADOW"] = str(i % 2)
            start = perf_counter_ns()
            snap = witness.snapshot()
            delta = api.render_compact_table(snap, prev=prev)
            times.append(perf_counter_ns() - start)
            assert bool(delta) == bool(i)
            assert digests.setdefault(flag, snap.snapshot_sha256) == snap.snapshot_sha256
            prev = snap
        assert len(set(digests.values())) == 2
        p95 = sorted(times)[949]
    finally:
        auditing = False
    assert not violations
    assert not any(map(forbidden, sys.modules))
    print(
        f"organs={len(prev.organs)} samples={len(times)} p95_ns={p95} violations={len(violations)}"
    )
    assert p95 < 1_000_000
