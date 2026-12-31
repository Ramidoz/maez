"""W4 shadow contracts, exercised with passive probes and generated turns only."""

from contextlib import closing
from dataclasses import FrozenInstanceError, asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys
from time import time_ns

import pytest

from core.body.live_schema_witness import (
    DEFAULT_SPECS,
    OrganWiringState,
    ProbeEvidence,
    diff_snapshots,
    render_compact_table,
)
from core.cognition.self_chronology import ApertureCoverage
from core.plastic.competence_proprioceptor import (
    Calibration,
    CognitiveOutcome,
    CompetenceProprioceptor,
    StructuralFeatures,
)

FLAG = "MAEZ_COMPETENCE_SHADOW"
ON = {FLAG: " yes "}
LENS = "memory_lens_workbench"
JETSON = "jetson_witness"
MECHANICAL = CognitiveOutcome(parse_failed=True)
TESTIMONY = CognitiveOutcome(support="SUPPORTED")


def _features(pressure=0.25):
    return StructuralFeatures(
        int(pressure * 1000), 1000, ApertureCoverage(5, 5), 0.3, 0.4, 0.2, 0.1, 3
    )


def _bridge(**options):
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

    return CompetenceShadowBridge(env=ON, **options)


def test_schema_reads_one_sample_and_emits_only_state_changes(tmp_path):
    from core.body.live_schema_bridge import LiveBodySchemaBridge, SchemaPollResult

    slots = 1
    env = {}
    path = tmp_path / "changes.jsonl"
    probes = {
        LENS: lambda: ProbeEvidence(shadow_slots=slots),
        JETSON: lambda: ProbeEvidence(registered=True, shadow=True),
    }
    bridge = LiveBodySchemaBridge(env=env, probes=probes, log_path=path)
    assert not path.exists()
    assert not bridge.verify_claim(LENS, "SHADOW_ONLY")
    first = bridge.poll()
    assert isinstance(first, SchemaPollResult) and first.changed is True
    assert first.delta == diff_snapshots(None, first.snapshot)
    assert first.compact_table == render_compact_table(first.snapshot)
    assert bridge.verify_claim(LENS, OrganWiringState.SHADOW_ONLY)
    assert not bridge.verify_claim(LENS, "ACTIVE_CLOSED_LOOP")
    assert not bridge.verify_claim("unknown_organ", "UNKNOWN_UNOBSERVED")
    initial = path.read_bytes()

    # Polling, operator reads and claim verification must agree even as inputs change.
    slots = 2
    payload = bridge.operator_payload()
    assert json.loads(json.dumps(payload)) == payload
    assert payload["snapshot_sha256"] == first.snapshot.snapshot_sha256
    assert datetime.fromisoformat(payload["observed_at_utc"]).tzinfo is UTC
    assert payload["changed_organs"] == sorted(first.delta)
    assert payload["live_influence"] is False
    assert payload["counts"] == {
        state.value: list(first.snapshot.states.values()).count(state) for state in OrganWiringState
    }
    rows = {row["name"]: row for row in payload["organs"]}
    assert set(rows) == set(first.snapshot.organs)
    assert rows[LENS] == dict(
        name=LENS,
        state="SHADOW_ONLY",
        live_allowed=False,
        shadow_slots=1,
        slot_limit=next(spec.slot_limit for spec in DEFAULT_SPECS if spec.organ_id == LENS),
        note="",
    )
    assert bridge.operator_payload() == payload
    quiet = bridge.poll()
    assert quiet.snapshot.snapshot_sha256 != first.snapshot.snapshot_sha256
    assert not quiet.changed and not quiet.delta and quiet.compact_table == ""
    assert bridge.operator_payload()["snapshot_sha256"] == quiet.snapshot.snapshot_sha256
    assert not bridge.operator_payload()["changed_organs"]
    assert bridge.poll().compact_table == "" and path.read_bytes() == initial

    env["MAEZ_JETSON_PHYSIOLOGY_SHADOW"] = "on"
    assert bridge.verify_claim(JETSON, "FLAG_PARKED")
    changed = bridge.poll()
    assert changed.changed and changed.compact_table == render_compact_table(
        changed.snapshot, quiet.snapshot
    )
    assert bridge.operator_payload()["changed_organs"] == [JETSON]
    assert bridge.verify_claim(JETSON, "SHADOW_ONLY")
    assert path.read_bytes().startswith(initial)
    start, change = map(json.loads, path.read_text().splitlines())
    assert start["snapshot_sha256"] == first.snapshot.snapshot_sha256
    assert change["delta"] == {JETSON: ["FLAG_PARKED", "SHADOW_ONLY"]}
    assert change["live_influence"] is False


def test_schema_failed_probe_and_unwritable_sink_are_observable_but_nonfatal(tmp_path):
    from core.body.live_schema_bridge import LiveBodySchemaBridge

    def broken():
        raise RuntimeError("private detail")

    path = tmp_path / "delta.jsonl"
    bridge = LiveBodySchemaBridge(env={}, probes={LENS: broken}, log_path=path)
    path.mkdir()  # The target changed after construction.
    assert bridge.poll().snapshot.states[LENS] is OrganWiringState.UNKNOWN_UNOBSERVED
    assert bridge.log_failures == 1
    assert "private detail" not in json.dumps(bridge.operator_payload())
    assert not bridge.poll().changed and bridge.log_failures == 1


def test_log_requires_current_host_permission_and_policy_errors_fail_closed(tmp_path):
    from core.body.live_schema_bridge import LiveBodySchemaBridge

    path = tmp_path / "logs" / "allowed.jsonl"
    path.parent.mkdir()
    env = {}
    authorized = True

    def policy(candidate):
        if not authorized:
            raise RuntimeError("policy unavailable")
        return candidate == path

    with pytest.raises(ValueError):
        LiveBodySchemaBridge(log_path=tmp_path / "denied.jsonl", path_policy=policy)
    bridge = LiveBodySchemaBridge(env=env, log_path=path, path_policy=policy)
    assert bridge.poll().changed
    original = path.read_bytes()
    authorized = False
    env["MAEZ_JETSON_PHYSIOLOGY_SHADOW"] = "1"
    assert bridge.poll().changed and bridge.log_failures == 1
    assert path.read_bytes() == original


@pytest.mark.parametrize("folder", ["memory", "logs"])
def test_isolated_sinks_reject_runtime_paths_and_aliases_before_open(folder, tmp_path, monkeypatch):
    from core.body.live_schema_bridge import LiveBodySchemaBridge

    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    root = tmp_path / folder
    root.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    for directory in (root, alias, Path(folder)):
        with pytest.raises(ValueError):
            LiveBodySchemaBridge(log_path=directory / "shadow.jsonl")
        with pytest.raises(ValueError):
            _bridge(db_path=directory / "shadow.db")
    assert not list(root.iterdir())
    target = tmp_path / "existing"
    target.write_bytes(b"untouched")
    (tmp_path / "delta.jsonl").hardlink_to(target)
    with pytest.raises(ValueError):
        LiveBodySchemaBridge(log_path=tmp_path / "delta.jsonl")
    (tmp_path / "shadow.db-journal").symlink_to(target)
    with pytest.raises(ValueError):
        _bridge(db_path=tmp_path / "shadow.db")
    assert target.read_bytes() == b"untouched" and not (tmp_path / "shadow.db").exists()


def test_ledger_never_claims_an_unrelated_sqlite_database_or_orphan_journal(tmp_path):
    path = tmp_path / "scores.db"
    journal = tmp_path / "scores.db-journal"
    journal.write_bytes(b"other data")
    with pytest.raises(ValueError):
        _bridge(db_path=path)
    assert journal.read_bytes() == b"other data" and not path.exists()
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as db:
        db.execute("CREATE TABLE unrelated(id INTEGER)")
    before = other.read_bytes()
    with pytest.raises(ValueError):
        _bridge(db_path=other)
    assert other.read_bytes() == before


@pytest.mark.parametrize("value", [None, "", "0", "off", "garbage"])
def test_disabled_is_a_strict_noop_even_for_invalid_arguments(value, tmp_path, monkeypatch):
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

    monkeypatch.delenv(FLAG, raising=False)
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    with closing(CompetenceShadowBridge(db_path=tmp_path / "unused.db")) as bridge:
        assert bridge.enabled is False
        assert bridge.pre_turn(None, None) is None
        assert bridge.post_turn(None, None) is None
        assert bridge.observe_mechanical(None, None) is None
        assert bridge.observe_testimony(None, None) is None
    monkeypatch.setenv(FLAG, "1")
    assert not CompetenceShadowBridge(env={}).enabled
    assert not list(tmp_path.iterdir())


def test_ticket_is_frozen_unique_and_requires_separate_score_witnesses():
    from core.plastic.competence_shadow_bridge import ShadowTurnTicket

    with closing(_bridge()) as bridge:
        assert bridge.enabled is True
        with pytest.raises(ValueError):
            bridge.observe_mechanical("missing", MECHANICAL)
        with pytest.raises(ValueError):
            bridge.pre_turn(" ", _features())
        with pytest.raises(ValueError):
            bridge.pre_turn("t1", replace(_features(), feature_contract_id="different"))
        start = time_ns()
        ticket = bridge.pre_turn("t1", _features())
        assert isinstance(ticket, ShadowTurnTicket) and ticket.turn_id == "t1"
        assert ticket.live_influence is False and start <= ticket.observed_at_ns <= time_ns()
        with pytest.raises(FrozenInstanceError):
            ticket.mechanical = ticket.testimony
        with pytest.raises(ValueError):
            bridge.pre_turn("t1", _features(0.9))
        before = bridge.save_state()
        with pytest.raises(ValueError):
            bridge.observe_mechanical("t1", TESTIMONY)
        with pytest.raises(ValueError):
            bridge.observe_testimony("t1", MECHANICAL)
        with pytest.raises(ValueError):
            bridge.post_turn("t1", replace(MECHANICAL, support="UNSUPPORTED"))
        assert bridge.post_turn("t1", CognitiveOutcome(support="UNAVAILABLE")) is None
        assert bridge.save_state() == before
        assert bridge.post_turn("t1", TESTIMONY) == ticket.testimony
        assert bridge.observe_mechanical("t1", MECHANICAL) == ticket.mechanical
        scored = bridge.save_state()
        with pytest.raises(ValueError):
            bridge.observe_mechanical("t1", MECHANICAL)
        with pytest.raises(ValueError):
            bridge.observe_testimony("t1", TESTIMONY)
        assert bridge.save_state() == scored and bridge.verify_integrity()


@pytest.mark.parametrize("alias", [1, True])
def test_sqlite_cannot_coerce_another_turn_into_a_committed_text_id(alias):
    with closing(_bridge()) as bridge:
        ticket = bridge.pre_turn("1", _features())
        before = bridge.save_state()
        with pytest.raises(ValueError):
            bridge.post_turn(alias, MECHANICAL)
        assert bridge.save_state() == before and bridge.verify_integrity()
        assert bridge.post_turn("1", MECHANICAL) == ticket.mechanical
        assert bridge.verify_integrity()


def test_only_base_structural_fields_can_enter_the_ledger(tmp_path):
    @dataclass(frozen=True)
    class Extra(StructuralFeatures):
        raw: str = "must not persist"

    @dataclass(frozen=True)
    class ExtraCoverage(ApertureCoverage):
        raw: str = "must not persist"

    path = tmp_path / "ledger.db"
    features = _features()
    with closing(_bridge(db_path=path)) as b:
        with pytest.raises(TypeError):
            b.pre_turn("t", Extra(**{**asdict(features), "aperture": features.aperture}))
        with pytest.raises(TypeError):
            b.pre_turn("t", replace(features, aperture=ExtraCoverage(1, 2)))
        b.pre_turn("t", features)
        b.post_turn("t", MECHANICAL)
        assert b.verify_integrity()
    assert b"must not persist" not in path.read_bytes()


def test_contradictory_feedback_matches_two_independent_heads_and_shadow_routes():
    options = dict(
        min_calibration_trials=3,
        decision_threshold=0.5,
        ema_window=2,
        learning_rate=0.2,
        min_learning_rate=0.12,
    )
    sensor = CompetenceProprioceptor(stream="mechanical", **options)
    testimony = CompetenceProprioceptor(stream="testimony", **options)
    f = _features()
    with closing(_bridge(**options)) as bridge:
        for seq in range(1, 5):
            ticket = bridge.pre_turn(str(seq), f)
            assert ticket.mechanical == sensor.predict(f)
            assert ticket.testimony == testimony.predict(f)
            if seq <= 3:
                assert ticket.mechanical.route == ticket.testimony.route == "unknown"
            else:
                assert ticket.mechanical.route == "verify_in_workshop"
                assert ticket.testimony.route == "direct"
            assert ticket.live_influence is False
            before = bridge.summary()["mechanical"]
            assert bridge.observe_testimony(str(seq), TESTIMONY) == testimony.observe(
                f, TESTIMONY, seq=seq
            )
            assert bridge.summary()["mechanical"] == before
            assert bridge.observe_mechanical(str(seq), MECHANICAL) == sensor.observe(
                f, MECHANICAL, seq=seq
            )
        for head in (sensor, testimony):
            actual = bridge.summary()[head.stream]
            assert isinstance(actual, Calibration) and actual.trials == 4 and actual.calibrated
            expected = head.calibration
            assert actual.brier == expected.brier
            assert actual.marginal_brier == expected.marginal_brier
            assert actual.ece == pytest.approx(expected.ece)
            assert actual.brier_skill_vs_marginal == pytest.approx(
                1 - expected.brier / expected.marginal_brier
            )
            assert asdict(actual)["brier_skill_vs_marginal"] == actual.brier_skill_vs_marginal


def test_overlapping_turns_score_the_issued_forecast_and_its_own_marginal():
    with closing(_bridge()) as bridge:
        first = bridge.pre_turn("older", _features())
        last = bridge.pre_turn("newer", _features())
        assert bridge.observe_mechanical("newer", MECHANICAL) == last.mechanical
        clean = CognitiveOutcome(truncated=False)
        assert bridge.post_turn("older", clean) == first.mechanical
        scores = bridge.summary()
        assert scores["mechanical"].trials == 2
        assert scores["mechanical"].brier == scores["mechanical"].marginal_brier == 0.25
        assert scores["mechanical"].ece == scores["mechanical"].brier_skill_vs_marginal == 0
        assert scores["testimony"].trials == 0
        assert scores["testimony"].brier_skill_vs_marginal is None


def test_held_out_brier_beats_training_prevalence_without_holdout_updates():
    def turns(seed, count):
        rng = Random(seed)
        for _ in range(count):
            pressure = rng.random()
            yield _features(pressure), rng.random() < pressure

    with closing(_bridge()) as bridge:
        labels = []
        for i, (features, error) in enumerate(turns(71, 500)):
            key = f"train-{i}"
            bridge.pre_turn(key, features)
            bridge.observe_mechanical(key, CognitiveOutcome(workshop_error=error))
            labels.append(error)
        state = bridge.save_state()
        rate = sum(labels) / len(labels)
        losses, baseline = [], []
        for i, (features, error) in enumerate(turns(29, 250)):
            ticket = bridge.pre_turn(f"holdout-{i}", features)
            assert ticket.mechanical.route == "unknown"  # no decision threshold
            assert not ticket.testimony.calibrated and ticket.testimony.p_error == 0.5
            losses.append((ticket.mechanical.p_error - error) ** 2)
            baseline.append((rate - error) ** 2)
        assert bridge.save_state() == state
        assert sum(losses) < sum(baseline)
        assert bridge.verify_integrity()
        print(
            f"heldout={len(losses)} Brier={sum(losses) / len(losses):.5f} "
            f"marginal={sum(baseline) / len(baseline):.5f}"
        )


def test_both_heads_round_trip_and_pending_tickets_survive_reopen(tmp_path):
    from core.plastic.competence_shadow_bridge import CompetenceShadowBridge

    path = tmp_path / "scores.db"
    with closing(_bridge(db_path=path, min_calibration_trials=1, decision_threshold=0.5)) as b:
        b.pre_turn("a", _features())
        b.observe_mechanical("a", MECHANICAL)
        b.observe_testimony("a", TESTIMONY)
        waiting = b.pre_turn("b", _features())
        state = b.save_state()
        assert sha256(state[:-32]).digest() == state[-32:]
        assert b.verify_integrity()
        summary = b.summary()
    with pytest.raises(ValueError):
        CompetenceShadowBridge.load_state(state[:-1] + bytes([state[-1] ^ 1]), env=ON)
    assert not CompetenceShadowBridge.load_state(state, env={}).enabled
    with pytest.raises(ValueError):
        _bridge(db_path=path, decision_threshold=0.8)
    with closing(CompetenceShadowBridge.load_state(state, env=ON)) as restored:
        assert restored.save_state() == state and restored.summary() == summary
        another = restored.pre_turn("repeat", _features())
        assert another.mechanical == waiting.mechanical
        assert another.testimony == waiting.testimony
    with closing(_bridge(db_path=path)) as resumed:
        assert resumed.save_state() == state and resumed.verify_integrity()
        with pytest.raises(ValueError):
            resumed.pre_turn("a", _features())
        with pytest.raises(ValueError):
            resumed.observe_mechanical("a", MECHANICAL)
        assert resumed.observe_testimony("b", TESTIMONY) == waiting.testimony
        assert resumed.summary()["mechanical"] == summary["mechanical"]
        assert resumed.summary()["testimony"].trials == 2
    with pytest.raises(ValueError):
        CompetenceShadowBridge.load_state(state, env=ON, db_path=path)


@pytest.mark.parametrize("damage", ["payload", "link", "live", "tail"])
def test_append_only_and_chain_integrity_even_after_trigger_restoration(tmp_path, damage):
    path = tmp_path / "ledger.sqlite"
    with closing(_bridge(db_path=path)) as b, closing(sqlite3.connect(path)) as db:
        b.pre_turn("a", _features())
        b.observe_mechanical("a", MECHANICAL)
        b.observe_testimony("a", TESTIMONY)
        assert b.verify_integrity()
        table = "competence_shadow_events"
        scores = db.execute(
            f"SELECT stream, live_influence FROM {table} WHERE stream IS NOT NULL ORDER BY seq"
        ).fetchall()
        assert scores == [("mechanical", 0), ("testimony", 0)]
        for stmt in (
            f"UPDATE {table} SET payload='{{}}'",
            f"DELETE FROM {table}",
            f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
        ):
            with pytest.raises(sqlite3.IntegrityError), db:
                db.execute(stmt)
        triggers = db.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)
        ).fetchall()
        with db:
            for name, _ in triggers:
                db.execute(f"DROP TRIGGER {name}")
            if damage == "tail":
                db.execute(f"DELETE FROM {table} WHERE seq=3")
            else:
                if damage == "live":
                    db.execute("PRAGMA ignore_check_constraints=ON")
                    db.execute(f"UPDATE {table} SET live_influence=1 WHERE seq=3")
                else:
                    db.execute(f"UPDATE {table} SET payload='{{}}' WHERE seq=2")
                # A valid local hash cannot repair a broken link or admit live influence.
                if damage in ("link", "live"):
                    seq = 2 if damage == "link" else 3
                    row = db.execute(f"SELECT * FROM {table} WHERE seq=?", (seq,)).fetchone()
                    raw = json.dumps(row[:-1], separators=(",", ":")).encode()
                    db.execute(
                        f"UPDATE {table} SET row_sha256=? WHERE seq=?",
                        (sha256(raw).hexdigest(), seq),
                    )
            for _, sql in triggers:
                db.execute(sql)
        assert not b.verify_integrity()
        with pytest.raises(ValueError):
            b.pre_turn("another", _features())
    with pytest.raises(ValueError):
        _bridge(db_path=path)


@pytest.mark.parametrize("lock_at", ["begin", "commit"])
def test_failed_sql_write_never_trains_or_consumes_a_ticket(tmp_path, lock_at):
    path = tmp_path / "scores.sqlite"
    with closing(_bridge(db_path=path)) as b, closing(sqlite3.connect(path)) as db:
        ticket = b.pre_turn("t", _features())
        before = b.save_state()
        if lock_at == "begin":
            db.execute("BEGIN IMMEDIATE")
        else:
            # A shared reader permits the checkpoint UPDATE and score INSERT but
            # prevents the writer obtaining the exclusive lock needed to commit.
            db.execute("BEGIN")
            db.execute("SELECT * FROM competence_shadow_events").fetchall()
        try:
            with pytest.raises(sqlite3.OperationalError):
                b.observe_mechanical("t", MECHANICAL)
        finally:
            db.rollback()
        assert b.save_state() == before
        assert b.observe_mechanical("t", MECHANICAL) == ticket.mechanical
        assert b.verify_integrity()


def test_fresh_process_imports_and_zero_io_default_schema():
    # No pytest plugins, site startup or ambient PYTHONPATH in the audited process.
    root = Path(__file__).resolve().parents[1]
    import numpy
    import yaml

    deps = {str(Path(package.__file__).resolve().parents[1]) for package in (numpy, yaml)}
    child = """
import os, sys
sys.path[:0] = sys.argv[1:]
package = os.path.join(sys.argv[1], "core", "memory")
denied = ("torch", "cuda", "cupy", "pynvml", "nvidia", "triton", "transformers",
          "llama_cpp", "ollama", "openai", "anthropic", "daemon", "maez_daemon",
          "core.routing", "core.brain", "core.plastic.bridge")
def forbidden(name):
    return "llm" in name.lower() or name.startswith(denied)

violations = []
sampling = False
def guard(event, args):
    blocked = event == "import" and forbidden(args[0])
    if event in {"open", "os.listdir", "os.scandir", "sqlite3.connect", "os.mkdir"}:
        path = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else ""
        parts = path.split("/")
        source = (event == "os.listdir" and path == package) or (
            event == "open" and path.startswith(package + os.sep) and path.endswith((".py", ".pyc"))
        )
        blocked = sampling or "logs" in parts or ("memory" in parts and not source)
    if blocked:
        violations.append((event, args[0]))
        raise AssertionError((event, args[0]))
sys.addaudithook(guard)
for event, value in (("import", "torch"), ("open", "memory/control"), ("open", "logs/control"),
                     ("os.listdir", os.path.join(sys.argv[1], "memory"))):
    try:
        sys.audit(event, value)
    except AssertionError:
        pass
assert len(violations) == 4
violations.clear()
from core.body.live_schema_bridge import LiveBodySchemaBridge
sampling = True
schema = LiveBodySchemaBridge(env={})
snap = schema.poll().snapshot
assert schema.operator_payload()["snapshot_sha256"] == snap.snapshot_sha256
assert all(schema.verify_claim(k,v) for k,v in snap.states.items())
assert not schema.poll().changed
sampling = False
from core.plastic.competence_shadow_bridge import CompetenceShadowBridge
from core.plastic.competence_proprioceptor import CognitiveOutcome, StructuralFeatures
from core.cognition.self_chronology import ApertureCoverage
sampling = True
off = CompetenceShadowBridge(env={})
assert off.pre_turn(None, None) is off.post_turn(None, None) is None
sampling = False
on = CompetenceShadowBridge(env={"MAEZ_COMPETENCE_SHADOW": "1"})
on.pre_turn("one", StructuralFeatures(1, 2, ApertureCoverage(1, 1), 0, 0, 0, 0, 0))
on.observe_mechanical("one", CognitiveOutcome(parse_failed=True))
on.observe_testimony("one", CognitiveOutcome(support="SUPPORTED"))
assert on.verify_integrity()
on.close()
assert not violations, violations
assert not any(map(forbidden, sys.modules)), list(filter(forbidden, sys.modules))
"""
    mask = os.getenv("MAEZ_TEST_CPU_MASK")
    prefix = ["taskset", "-c", mask] if mask else []
    result = subprocess.run(
        [*prefix, sys.executable, "-I", "-S", "-B", "-c", child, str(root), *sorted(deps)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            **os.environ,
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "CUDA_VISIBLE_DEVICES": "",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
