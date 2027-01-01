"""Offline trials with synthetic signals, real pre-turn tickets and process exits."""

from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys
from time import time_ns

import pytest

from core.actions.os_witness import ProcessChannelWitness
from core.cognition.self_chronology import ApertureCoverage
from core.memory.reconsolidation_graph import ProcessOutcome
from core.plastic.competence_proprioceptor import CognitiveOutcome, StructuralFeatures
from core.plastic.competence_shadow_bridge import CompetenceShadowBridge
from core.plastic.earned_autonomy import EarnedAutonomyRegistry


@pytest.fixture
def bridge(tmp_path):
    from core.plastic.earned_autonomy_bridge import EarnedAutonomyGraduationBridge

    return EarnedAutonomyGraduationBridge(tmp_path / "registry.db")


def detect(root, present=True, *, stamp=None):
    # The detector exits zero iff the target (e.g. a mechanical error) is present.
    result = subprocess.run(
        ["grep", "-Fx", "private-target"],
        input="private-target" if present else "other",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == int(not present)
    channel = ProcessChannelWitness.from_completed_process(result)
    return ProcessOutcome(root, time_ns() if stamp is None else stamp, channel)


def features(signal):
    return StructuralFeatures(
        int(signal) * 100, 100, ApertureCoverage(1, 2), *([float(signal)] * 4), 1
    )


def test_mechanical_graduation_request_and_rolling_withdrawal(bridge, tmp_path):
    from core.plastic.earned_autonomy_bridge import (
        CompetenceGraduationTrack,
        ConsentCardRequest,
        EarnedAutonomyGraduationBridge,
    )

    track = bridge.register_competence_track("v1", min_trials=48, window=8)
    assert isinstance(track, CompetenceGraduationTrack)
    assert track.organ == "competence_mechanical:v1"
    db = EarnedAutonomyRegistry(tmp_path / "registry.db")
    (config,) = db.history(track.organ)
    assert config["covenant_touch"] is True
    assert (config["min_trials"], config["window"], config["n_placebos"]) == (48, 8, 199)
    assert (config["alpha"], config["rolling_alpha"]) == (0.05, 0.01)
    with pytest.raises(ValueError):
        bridge.register_competence_track("v1", min_trials=96)
    with pytest.raises(PermissionError):
        bridge.build_consent_card_request(track.organ)

    rng = Random(47)
    errors = 0
    with closing(CompetenceShadowBridge(env={"MAEZ_COMPETENCE_SHADOW": "1"})) as source:
        for i in range(64):
            error = bool(i % 2)
            source.pre_turn(str(i), features(error))
            source.observe_mechanical(str(i), CognitiveOutcome(parse_failed=error))
            errors += error

        def trial(i, *, shift=False):
            nonlocal errors
            signal = bool(rng.getrandbits(1))
            root = f"private-root-{i}"
            ticket = source.pre_turn(f"private-turn-{i}", features(signal))
            marginal = errors / (64 + i)
            pending = bridge.forecast_competence(
                track, ticket, incumbent_prob=marginal, execution_root_id=root
            )
            assert pending["incumbent"] == marginal
            assert pending["shadow"] == ticket.mechanical.p_error
            assert pending["recorded_at_ns"] >= ticket.observed_at_ns
            if i == 0:
                assert db.history(track.organ)[-1] == pending
            outcome = detect(root, signal ^ shift)
            result = bridge.observe_competence(track, outcome)
            errors += outcome.value
            source.observe_mechanical(
                ticket.turn_id, CognitiveOutcome(parse_failed=bool(outcome.value))
            )
            return result

        for i in range(47):
            assert trial(i)["state"] == "SHADOW"
        decision = trial(47)
        assert len(decision["gate"]["placebo_lifts"]) == 199
        (status,) = bridge.evaluate_readiness().organs
        assert status.state == "ELIGIBLE_FOR_CONSENT" and status.eligible_for_consent
        assert status.n == 48 and status.brier_lift > 0 and status.ci95[0] > 0
        assert status.placebo_p == 0.005 and status.live_influence is False
        card = bridge.build_consent_card_request(track.organ)
        assert isinstance(card, ConsentCardRequest)
        assert card.live_applied is False and card.status == status
        assert card.decisions == (19, 20, 21, 40, 41)
        assert card.evaluation_sha256 == decision["receipt_sha256"]
        assert card.registry_sha256 == decision["receipt_sha256"]
        payload = asdict(card)
        seal = payload.pop("sha256")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        assert seal == sha256(canonical.encode()).hexdigest()
        assert "private" not in canonical
        for consent in (None, card):
            with pytest.raises(PermissionError):
                bridge.activate_live(track.organ, consent_card=consent)
        for i in range(48, 56):
            if trial(i, shift=True)["state"] == "DORMANT":
                break
    reopened = EarnedAutonomyGraduationBridge(db.path)
    (status,) = reopened.evaluate_readiness().organs
    assert status.state == "DORMANT" and not status.eligible_for_consent
    assert status.pullback_reason == "rolling_regression" and status.n > 48
    assert status.rolling_lift < 0 and status.placebo_p == 0.005
    with pytest.raises(PermissionError):
        reopened.build_consent_card_request(track.organ)
    with pytest.raises(PermissionError):
        replace(card, status=status)
    assert all(e["live_influence"] is False for e in db.history(track.organ))


def test_recall_control_and_content_free_snapshot(bridge, tmp_path):
    from core.plastic.earned_autonomy_bridge import (
        EarnedAutonomyGraduationBridge,
        GraduationReport,
        RecallRankerGraduationTrack,
        render_markdown_report,
    )

    strong = bridge.register_recall_ranker_track("v2", min_trials=48, window=8)
    flat = bridge.register_recall_ranker_track("v1", min_trials=48, window=8)
    assert isinstance(strong, RecallRankerGraduationTrack)
    assert strong.organ == "consequence_recall_ranker:v2"
    rng = Random(13)
    for i in range(48):
        root = f"private-root-{i}"
        signal = bool(rng.getrandbits(1))
        for track, p in ((strong, 0.95 if signal else 0.05), (flat, 0.5)):
            bridge.forecast_recall_ranker(
                track, execution_root_id=root, incumbent_prob=0.5, shadow_prob=p
            )
        # Both versions committed before this one common witness.
        outcome = detect(root, signal)
        for track in (strong, flat):
            bridge.observe_recall_ranker(track, outcome)
    report = bridge.evaluate_readiness()
    assert isinstance(report, GraduationReport) and report.live_influence is False
    control, winner = report.organs
    assert control.organ == flat.organ and control.state == "SHADOW"
    assert control.placebo_p == 1.0 and control.brier_lift == 0
    assert winner.eligible_for_consent and winner.placebo_p == 0.005
    card = bridge.build_consent_card_request(strong.organ)
    assert card.status == winner and card.registry_sha256 == report.registry_sha256
    with pytest.raises(PermissionError):
        bridge.build_consent_card_request(flat.organ)
    reopened = EarnedAutonomyGraduationBridge(tmp_path / "registry.db")
    assert report.to_json() == reopened.evaluate_readiness().to_json()
    assert json.loads(report.to_json())["organs"][1]["organ"] == strong.organ
    md = render_markdown_report(report)
    assert "Plain English" in md and "owner review" in md and "Brier" in md
    assert "0.005" in md and "ELIGIBLE_FOR_CONSENT" in md
    assert "private" not in md + report.to_json()
    assert "squared error" in md


@pytest.mark.parametrize(
    "case", ["fake", "early", "equal", "future", "wrong", "replay", "duplicate", "skip"]
)
def test_failed_provenance_is_terminal_and_never_scored(bridge, case):
    track = bridge.register_recall_ranker_track("v1")
    pending = bridge.forecast_recall_ranker(track, "r", 0.5, 0.7)
    stamp = pending["recorded_at_ns"]
    outcome = detect("r")
    if case in ("replay", "duplicate"):
        bridge.observe_recall_ranker(track, outcome)
    with pytest.raises(ValueError, match="provenance"):
        if case in ("duplicate", "skip"):
            bridge.forecast_recall_ranker(track, "r" if case == "duplicate" else "new", 0.5, 0.8)
        else:
            bad = {
                "fake": CognitiveOutcome(support="SUPPORTED"),
                "early": detect("r", stamp=stamp - 1),
                "equal": detect("r", stamp=stamp),
                "future": detect("r", stamp=time_ns() + 10**12),
                "wrong": detect("other"),
                "replay": outcome,
            }
            bridge.observe_recall_ranker(track, bad[case])
    (status,) = bridge.evaluate_readiness().organs
    assert status.state == "DORMANT" and status.pullback_reason == "provenance"
    assert status.n == int(case in ("replay", "duplicate"))
    with pytest.raises(PermissionError):
        bridge.build_consent_card_request(track.organ)


def test_heads_and_tracks_are_disjoint(bridge):
    track = bridge.register_competence_track("v1")
    with closing(CompetenceShadowBridge(env={"MAEZ_COMPETENCE_SHADOW": "1"})) as source:
        ticket = source.pre_turn("turn", features(True))
    for bad in (
        None,
        replace(ticket, mechanical=ticket.testimony),
        replace(ticket, observed_at_ns=time_ns() + 10**12),
    ):
        with pytest.raises((TypeError, ValueError)):
            bridge.forecast_competence(track, bad, 0.5, "r")
    with pytest.raises(ValueError):
        bridge.forecast_recall_ranker(track.organ, "r", 0.5, 0.7)
    bridge.forecast_competence(track, ticket, 0.5, "r")
    with pytest.raises(ValueError):
        bridge.observe_recall_ranker(track.organ, detect("r"))
    with pytest.raises(ValueError, match="provenance"):
        bridge.observe_competence(track, CognitiveOutcome(support="SUPPORTED"))
    assert bridge.evaluate_readiness().organs[0].n == 0


@pytest.mark.parametrize("tamper", ["hash", "influence", "previous", "truncated"])
def test_audit_checks_the_entire_registry(bridge, tmp_path, tamper):
    bridge.register_competence_track("v1")
    bridge.register_recall_ranker_track("v1")
    with closing(sqlite3.connect(tmp_path / "registry.db")) as db, db:
        if tamper == "truncated":
            db.execute("DROP TRIGGER no_delete")
            db.execute("DELETE FROM autonomy_events WHERE seq=2")
        else:
            db.execute("DROP TRIGGER no_update")
            (row,) = db.execute("SELECT payload FROM autonomy_events WHERE seq=2").fetchone()
            event = json.loads(row)
            if tamper == "influence":
                event["live_influence"] = True
            elif tamper == "previous":
                event["previous"] = ""
            damaged = json.dumps(event, sort_keys=True, separators=(",", ":"))
            mark = sha256(damaged.encode()).hexdigest() if tamper != "hash" else "bad"
            db.execute(
                "UPDATE autonomy_events SET payload=?,receipt_sha256=? WHERE seq=2", (damaged, mark)
            )
    with pytest.raises(ValueError):
        bridge.evaluate_readiness()
    with pytest.raises(ValueError):
        bridge.build_consent_card_request("competence_mechanical:v1")


def test_hash_linked_evaluation_without_witnesses_cannot_graduate(bridge, tmp_path):
    track = bridge.register_recall_ranker_track("v1")
    tip = bridge.evaluate_readiness().registry_sha256
    event = dict(
        organ=track.organ,
        kind="evaluation",
        state="ELIGIBLE_FOR_CONSENT",
        previous=tip,
        live_influence=False,
        n=200,
        violations=0,
        recorded_at_ns=time_ns(),
        gate=dict(passed=True, lift=0.1, ci95=[0.09, 0.11], placebo_p=0.005),
    )
    payload = json.dumps(event, sort_keys=True, separators=(",", ":"))
    with closing(sqlite3.connect(tmp_path / "registry.db")) as db, db:
        db.execute(
            "INSERT INTO autonomy_events(payload,receipt_sha256) VALUES (?,?)",
            (payload, sha256(payload.encode()).hexdigest()),
        )
    with pytest.raises(ValueError):
        bridge.build_consent_card_request(track.organ)


def test_isolation_and_public_identifiers(bridge, tmp_path):
    for name in ("memory", "logs"):
        path = tmp_path / name / "live.db"
        path.parent.mkdir()
        with pytest.raises(ValueError):
            type(bridge)(path)
        assert not path.exists()
    for version in ("", "private text", "v1\n", "foo:bar", "|", None):
        with pytest.raises(ValueError):
            bridge.register_competence_track(version)
    assert bridge.evaluate_readiness().organs == ()


def test_isolated_import_and_trial(tmp_path):
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            """
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
forbidden = ("torch", "cuda", "cupy", "llm", "transformers", "openai", "anthropic",
             "ollama", "brain_gateway", "claude_tier", "recall_ranker")
attempted = []
def audit(event, args):
    if event == "import" and any(word in args[0].lower() for word in forbidden):
        attempted.append(args[0])
        raise AssertionError(args[0])
sys.addaudithook(audit)
from core.plastic import earned_autonomy_bridge as bridge
assert Path(bridge.__file__).resolve().parents[2] == root
b = bridge.EarnedAutonomyGraduationBridge(sys.argv[2])
b.register_competence_track("v1")
track = b.register_recall_ranker_track("v1")
b.forecast_recall_ranker(track, "r", 0.5, 0.7)
assert len(b.evaluate_readiness().organs) == 2
assert not attempted
assert not [m for m in sys.modules if any(word in m.lower() for word in forbidden)]
""",
            str(Path(__file__).resolve().parents[1]),
            str(tmp_path / "child.db"),
        ],
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert child.returncode == 0, child.stdout + child.stderr
