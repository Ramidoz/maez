"""Offline, generated witnesses only. No live journal, model, runner or delivery path."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryFile
from time import perf_counter_ns, thread_time_ns

import numpy as np
import pytest


def test_import_boundary():
    """Exercise both organs in a fresh, serial, CPU-pinned pytest process."""
    if os.environ.get("CHRONOLOGY_IMPORT_CHILD") != "1":
        env = dict(
            os.environ,
            CHRONOLOGY_IMPORT_CHILD="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            LD_LIBRARY_PATH="/home/rohit/maez/vendor/sqlite/lib",
        )
        result = subprocess.run(
            [
                "taskset",
                "-c",
                "0-3,10-31",
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"{__file__}::test_import_boundary",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout
        return

    forbidden = {
        "torch",
        "cuda",
        "cupy",
        "nvidia",
        "transformers",
        "llama_cpp",
        "ollama",
        "openai",
        "anthropic",
        "vllm",
        "litellm",
        "llm",
        "core.llm",
        "core.llm_client",
        "core.routing.llm_client",
        "core.brain",
        "core.plastic.bridge",
    }
    attempted = []

    class BlockModels:
        def find_spec(self, fullname, path, target=None):
            if fullname in forbidden:
                attempted.append(fullname)
                raise AssertionError(fullname)

    guard = BlockModels()
    sys.meta_path.insert(0, guard)
    try:
        from core.cognition import self_chronology as sc
        from core.plastic import competence_proprioceptor as cp

        root = Path(__file__).resolve().parents[1]
        assert Path(sc.__file__).resolve() == root / "core/cognition/self_chronology.py"
        assert Path(cp.__file__).resolve() == root / "core/plastic/competence_proprioceptor.py"
        events = [sc.SelfEvent("skill_attempt", 4, 100)]
        assert not sc.verify_draft_chronology("attempt #4 at 00:01:40", events)
        model = cp.CompetenceProprioceptor()
        model.observe(_features(), cp.CognitiveOutcome(parse_failed=True), seq=1)
        assert model.load_state(model.save_state()).predict(_features()) == model.predict(
            _features()
        )
        assert not attempted
        assert forbidden.isdisjoint(sys.modules)
    finally:
        sys.meta_path.remove(guard)


def test_producer_projections_preserve_identity_time_and_uncertainty():
    from core.cognition.self_chronology import SelfChronologySpine, SelfEvent
    from core.time.temporal_spine import diagnostics_snapshot

    before = diagnostics_snapshot()
    start = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    attempt = SelfEvent.from_record(
        "skill_attempt", dict(id=10, name="duplicate_note_detector", at=start.timestamp() + 0.125)
    )
    run = SelfEvent.from_record("apprentice_run", dict(id=10, at=start.isoformat(), ok=None))
    receipt = SelfEvent.from_record(
        "tool_receipt",
        dict(
            execution_root_id="ab33",
            started_at=start.timestamp() + 1,
            ended_at=start.timestamp() + 3,
            stdout_excerpt="do not retain",
        ),
    )
    card = SelfEvent.from_record(
        "between_turn",
        dict(
            request_id="r-10", resolved_at="2026-11-30T22:00:05-05:00", observation="do not retain"
        ),
    )
    gap = dict(
        instance_id="i9",
        started_at="2026-12-01T03:02:00Z",
        continuity_break=True,
        previous_last_seen_alive="2026-12-01T03:00:10Z",
        shutdown_time_known=False,
    )
    with pytest.raises(ValueError):
        SelfEvent.from_record("runtime_break", gap)
    gap.update(shutdown_time_known=True, previous_clean_shutdown_at="2026-12-01T03:00:11Z")
    pause = SelfEvent.from_record("runtime_break", gap)
    with pytest.raises(ValueError):
        SelfEvent.from_record("runtime_break", dict(gap, continuity_break=False))
    spine = SelfChronologySpine([card, pause, receipt, run, attempt, card])
    assert [e.id for e in spine.events] == [10, 10, "ab33", "r-10", "i9"]
    assert [e.at for e in spine.events] == [
        start + timedelta(seconds=s) for s in (0, 0.125, 1, 5, 11)
    ]
    assert all(e.at.tzinfo is UTC for e in spine.events)
    assert pause.end_at - pause.at == timedelta(seconds=109)
    assert receipt.end_at - receipt.at == timedelta(seconds=2)
    assert "do not retain" not in repr(spine.events)
    assert diagnostics_snapshot() == before
    with pytest.raises(ValueError):
        SelfChronologySpine([run, replace(run, at=start - timedelta(seconds=1))])
    for at in (True, float("nan"), float("inf"), None, "2026-12-01", "unknown"):
        with pytest.raises(ValueError):
            SelfEvent("skill_attempt", 1, at)
    with pytest.raises(ValueError):
        SelfEvent("tool_receipt", "r", 2, 1)


def test_incomplete_boundaries_cannot_become_points():
    from core.cognition.self_chronology import SelfEvent

    with pytest.raises(ValueError):
        SelfEvent.from_record(
            "tool_receipt", dict(execution_root_id="abc", started_at=4, ended_at=None)
        )
    with pytest.raises(ValueError):
        SelfEvent.from_record(
            "runtime_break",
            dict(
                instance_id="i1",
                started_at=None,
                continuity_break=True,
                shutdown_time_known=True,
                previous_clean_shutdown_at=3,
            ),
        )
    with pytest.raises(ValueError):
        SelfEvent("skill_attempt", 1, 2, seq=True)


def test_project_host_receipt_and_resolution_without_executing_an_action():
    from core.actions.execution_identity import build_execution_receipt
    from core.cognition.between_turn_events import BetweenTurnEvent
    from core.cognition.self_chronology import SelfEvent, verify_draft_chronology

    receipt = build_execution_receipt(
        execution_root_id="ab12",
        action="read_file",
        params={},
        tier=0,
        authority_decision="denied",
        execution_started=False,
        execution_completed=False,
        result_status="blocked",
        started_at=4,
        ended_at=6,
    )
    resolution = BetweenTurnEvent(
        "abc", "read_file", "open", "denied", "no", False, False, resolved_at="1970-01-01T00:00:07Z"
    )
    events = [
        SelfEvent.from_record("tool_receipt", receipt),
        SelfEvent.from_record("between_turn", vars(resolution)),
    ]
    assert not verify_draft_chronology(
        "Receipt ab12 ended at 00:00:06. Card abc at 00:00:07.", events
    )
    assert verify_draft_chronology("Card abc before receipt ab12", events)


def test_journal_order_is_independent_of_the_sorted_working_set_rank():
    from core.cognition.self_chronology import SelfEvent, compute_temporal_relations

    # A backstep of the wall clock must not manufacture journal corroboration.
    pair, inverse = compute_temporal_relations(
        [SelfEvent("skill_attempt", 31, 12), SelfEvent("skill_attempt", 32, 10)]
    )
    assert pair.seq_a_lt_seq_b and pair.journal_precedes is False
    assert not inverse.seq_a_lt_seq_b and inverse.journal_precedes is True
    cross, _ = compute_temporal_relations([pair.a, SelfEvent("apprentice_run", 33, 15)])
    assert cross.journal_precedes is None


def test_directed_relations_include_points_containment_overlap_and_meeting():
    from core.cognition.self_chronology import (
        SelfChronologySpine,
        SelfEvent,
        compute_temporal_relations,
    )

    events = [
        SelfEvent("tool_receipt", "outer", 1, 5),
        SelfEvent("tool_receipt", "inner", 2, 4),
        SelfEvent("tool_receipt", "cross", 3, 6),
        SelfEvent("skill_attempt", 10, 5),
        SelfEvent("skill_attempt", 2, 5),
        SelfEvent("skill_attempt", 1, 2.25),
    ]
    pairs = compute_temporal_relations(reversed(events))
    assert pairs == compute_temporal_relations(events)
    assert len(pairs) == 30
    by_id = {(p.a.id, p.b.id): p for p in pairs}
    assert by_id["outer", 2].relation == "PRECEDES"
    assert by_id[2, "outer"].relation == "FOLLOWS"
    assert by_id["cross", "outer"].relation == "OVERLAPS"
    assert by_id["inner", "outer"].relation == "DURING"
    assert by_id["outer", "inner"].relation == "CONTAINS"
    assert by_id[1, "inner"].relation == "DURING"
    assert by_id[10, 2].relation == "CONCURRENT"
    assert by_id[1, "outer"].delta_seconds == -1.25
    assert by_id[2, 10].seq_a_lt_seq_b is True
    assert by_id[10, 2].seq_a_lt_seq_b is False
    assert [e.seq for e in SelfChronologySpine(events).events] == list(range(1, 7))


def test_100_permuted_journals_and_draft_inversions():
    from core.cognition.self_chronology import (
        ChronologyViolation,
        SelfChronologySpine,
        SelfEvent,
        compute_temporal_relations,
        verify_draft_chronology,
    )

    rng = Random(24299)
    timings, build_times = [], []
    orders = caught = false_positives = valid = inversions = 0
    for replay in range(100):
        base = datetime(2026, 11, 1, 23, 59, 45, tzinfo=UTC) + timedelta(days=replay)
        at = base.timestamp()
        first = rng.randrange(1, 10000)
        journal = []
        for j in range(rng.randint(4, 9)):
            at += rng.randint(1, 29)
            if j < 2 or j % 2:
                event = SelfEvent.from_record(
                    "skill_attempt",
                    dict(id=first + j, at=at, name="duplicate_note_detector", failed=int(j == 0)),
                )
            else:
                event = SelfEvent.from_record(
                    "tool_receipt",
                    dict(execution_root_id=f"root-{j}", started_at=at, ended_at=at + 0.375),
                )
            journal.append(event)
        shuffled = rng.sample(journal, len(journal))
        if shuffled == journal:
            shuffled.reverse()
        t0 = perf_counter_ns()
        spine = SelfChronologySpine(shuffled)
        pairs = compute_temporal_relations(spine.events)
        build_times.append(perf_counter_ns() - t0)
        expected = [e.id for e in journal]
        assert [e.id for e in spine.events] == expected
        assert len(pairs) == len(journal) * (len(journal) - 1)
        for p in pairs:
            i, j = expected.index(p.a.id), expected.index(p.b.id)
            assert (p.a.seq, p.b.seq) == (i + 1, j + 1)
            assert p.seq_a_lt_seq_b == (i < j)
            assert p.delta_seconds == (journal[j].at - journal[i].at).total_seconds()
            assert p.relation == ("PRECEDES" if i < j else "FOLLOWS")
        orders += 1

        a, b = (f"attempt #{e.id}" for e in journal[:2])
        x, y = (e.at.strftime("%H:%M:%S") for e in journal[:2])
        z = journal[2].at.isoformat()
        good = [
            f"First {a} at {x} UTC, then {b} at {y} UTC. Receipt root-2 at {z}.",
            f"{b} happened after {a}.",
            f"{a} before {b}",
            f"{a} was earlier than {b}.",
            f"{b} was later than {a}.",
            f"{a} came first, {b} came later.",
            f"At {y} UTC, {b} ran. At {x} UTC, {a} ran.",
            f"{x} then {y}",
        ]
        bad = [
            f"{b} then {a}",
            f"{a} after {b}",
            f"{b} before {a}",
            f"{b} was earlier than {a}",
            f"{a} was later than {b}",
            f"First {b}, then {a}.",
            f"{b} came first, {a} came later.",
            f"{y} then {x}",
            f"{a} at {y} UTC, {b} at {x} UTC.",
            f"At {y} UTC, {a} ran. At {x} UTC, {b} ran.",
            f"Receipt root-2 at {journal[1].at.isoformat()}",
        ]
        for draft in good + bad:
            t0 = perf_counter_ns()
            violations = verify_draft_chronology(draft, shuffled)
            timings.append(perf_counter_ns() - t0)
            if draft in good:
                valid += 1
                false_positives += bool(violations)
                assert not violations, (draft, violations)
                continue
            inversions += 1
            assert violations, draft
            assert all(isinstance(v, ChronologyViolation) for v in violations)
            if draft in bad[:8]:
                (v,) = violations
                assert v.kind == "order" and v.operator == "<"
                assert (v.left.id, v.right.id) == (first + 1, first)
                assert v.left.at > v.right.at
            else:
                assert len(violations) == (1 if draft == bad[-1] else 2)
                assert all(
                    v.kind == "timestamp" and v.operator == "==" and v.claimed_at != v.left.at
                    for v in violations
                )
            caught += 1

    build, verify = np.percentile(build_times, 95) / 1e6, np.percentile(timings, 95) / 1e6
    print(
        f"replays={orders}/100 caught={caught}/{inversions} FP={false_positives}/{valid} "
        f"spine+pairs_p95_ms={build:.4f} verifier_p95_ms={verify:.4f}"
    )
    assert orders == 100 and caught == inversions == 1100 and false_positives == 0
    assert build < 1.0 and verify < 1.0


def test_citations_have_scope_precision_and_no_implicit_mention_order():
    from core.cognition.self_chronology import SelfEvent, verify_draft_chronology

    events = [
        SelfEvent("skill_attempt", 1, "2026-10-01T10:10:10.125Z"),
        SelfEvent("skill_attempt", 12, "2026-10-01T10:10:14Z"),
        SelfEvent("apprentice_run", 1, "2026-10-02T10:10:14Z"),
    ]
    for draft in (
        "Attempt 12 and attempt 1.",
        "Attempt #12 was not before attempt #1.",
        "Attempt #12 was logged. Before lunch I reviewed attempt #1.",
        "Attempt #1 at 10:10:10 UTC. Run #1 at 10:10:14.",
        "After attempt #1, attempt #12 ran.",
        "Before attempt 12, attempt 1 ran.",
        "Attempt 1 at 2026-10-01T05:10:10.125-05:00",
        "10:10:14 then 10:10:10",
        "Attempt 123 at 10:10:10.",
        "Attempt #1. A different clock read 19:00:00.",
    ):
        assert not verify_draft_chronology(draft, events), draft
    for draft in (
        "Attempt 1 at 10:10:10.126Z",
        "Attempt #1 at 2026-10-02T10:10:10Z",
        "After attempt #12, attempt #1 ran.",
        "Before attempt 1, attempt 12 ran.",
        "Earlier, attempt #12. Later, attempt #1.",
        "Attempt #12 earlier, attempt #1 later.",
        "[skill_attempt:12] before [skill_attempt:1]",
        "run #1 then attempt #12",
    ):
        assert verify_draft_chronology(draft, events), draft


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        ("Attempt #1 at 2026-10-01T05:10:10.125-0500", ()),
        ("Attempt #1 at 2026-10-01T10:10:10.125-0500", ("timestamp",)),
        ("Attempt #12 was logged. Before attempt #1, I made coffee.", ()),
        ("Attempt #12 failed. I checked the first result for attempt #1.", ()),
        ("Attempt 12 was the first successful try. Attempt 1 failed.", ()),
        ("Attempt 12 was later than attempt 1. Earlier, attempt 1 had failed.", ()),
        ("Attempt 1 at 10:10:10.125Z came earlier, attempt 12 at 10:10:14Z came later.", ()),
        (
            "Attempt 12 at 10:10:14.000Z came earlier, attempt 1 at 10:10:10Z came later.",
            ("order",),
        ),
        ("At 10:10:14Z, attempt 12 was before 10:10:10Z, attempt 1.", ("order",)),
        ("Attempt #12 at 10:10:14 UTC, then #1 at 10:10:10 UTC.", ("order",)),
        ("The first attempt at 10:10:14 UTC, then the retry at 10:10:10 UTC.", ("order",)),
        ("The first attempt was at 10:10:14 UTC and the second at 10:10:10 UTC.", ("order",)),
        (
            "The earlier attempt was at 10:10:14 UTC. The later attempt was at 10:10:10 UTC.",
            ("order",),
        ),
        ("The later attempt was at 10:10:14 UTC. The earlier attempt was at 10:10:10 UTC.", ()),
        (
            "Attempt 1 failed at 10:10:14 UTC. Attempt 12 passed at 10:10:10 UTC.",
            ("timestamp", "timestamp"),
        ),
        ("Attempt 12. Earlier, attempt 1.", ()),
        ("Attempt 1. Earlier, attempt 12.", ("order",)),
        ("Receipt outer ended after receipt inner.", ()),
        ("Receipt outer ended before receipt inner.", ("order",)),
    ],
)
def test_local_time_and_order_claims(draft, expected):
    from core.cognition.self_chronology import SelfEvent, verify_draft_chronology

    events = [
        SelfEvent("skill_attempt", 1, "2026-10-01T10:10:10.125Z"),
        SelfEvent("skill_attempt", 12, "2026-10-01T10:10:14Z"),
        SelfEvent("tool_receipt", "outer", 1, 5),
        SelfEvent("tool_receipt", "inner", 2, 4),
    ]
    violations = verify_draft_chronology(draft, events)
    assert tuple(v.kind for v in violations) == expected
    if violations and "ended" in draft:
        assert violations[0].endpoint == "end"
        assert violations[0].left.end_at > violations[0].right.end_at


def test_timestamp_witness_preserves_claimed_precision_without_borrowing_digits():
    from core.cognition.self_chronology import SelfEvent, verify_draft_chronology

    event = SelfEvent("skill_attempt", 1, "2026-10-01T10:10:10.125Z")
    draft = "Attempt 1 at 2026-10-01T10:10:12.1Z."
    (violation,) = verify_draft_chronology(draft, [event])
    assert violation.claimed_at == datetime(2026, 10, 1, 10, 10, 12, 100000, tzinfo=UTC)
    assert violation.resolution_us == 100000
    assert draft[slice(*violation.span)] == "2026-10-01T10:10:12.1Z"


def test_aperture_requires_counts_and_positive_evidence_of_absence():
    from core.cognition.self_chronology import ApertureCoverage

    full = ApertureCoverage(48, 48, match_count=0)
    page = ApertureCoverage(12, 148, match_count=0)
    assert full.exhaustive and full.coverage_ratio == 1 and full.confirmed_absence
    assert page.partial and not page.exhaustive and not page.confirmed_absence
    assert page.coverage_ratio == 12 / 148
    assert not ApertureCoverage(1, 2500, match_count=0).confirmed_absence
    assert not ApertureCoverage(48, 48).confirmed_absence
    assert not ApertureCoverage(48, 48, match_count=2).confirmed_absence
    assert not full.confirmed_lifetime_absence
    assert replace(full, scope="lifetime").confirmed_lifetime_absence
    assert not replace(page, scope="lifetime").confirmed_lifetime_absence
    assert ApertureCoverage(0, 0, match_count=0).confirmed_absence
    assert ApertureCoverage(0, 0).coverage_ratio == 1.0
    for args in ((2, 1), (-1, 2), (0, -1), (True, 1), (1, 1.0), (1, 2, 2), (1, 2, -1)):
        with pytest.raises(ValueError):
            ApertureCoverage(*args)


def _features(**changes):
    from core.cognition.self_chronology import ApertureCoverage
    from core.plastic.competence_proprioceptor import StructuralFeatures

    base = StructuralFeatures(
        prompt_tokens=250,
        n_ctx=1000,
        aperture=ApertureCoverage(20, 20),
        recall_entropy=0.15,
        multi_hop_density=0.2,
        arithmetic_density=0.3,
        temporal_density=0.1,
        domain_support_count=12,
    )
    return replace(base, **changes)


def test_inputs_are_structural_only_and_predictions_do_not_teach():
    from core.cognition.self_chronology import ApertureCoverage
    from core.plastic.competence_proprioceptor import CompetenceProprioceptor, CognitiveOutcome

    model = CompetenceProprioceptor()
    initial = model.save_state()
    assert (
        model.calibration.trials == 0 and model.calibration.brier is model.calibration.ece is None
    )
    assert model.predict(_features()).p_error == 0.5
    assert (
        model.predict(_features(aperture=ApertureCoverage(1, 1000))).route == "bind_epistemic_limit"
    )
    for bad in (
        dict(n_ctx=0),
        dict(prompt_tokens=True),
        dict(prompt_tokens=-1),
        dict(recall_entropy=np.nan),
        dict(temporal_density=1.1),
        dict(arithmetic_density=-1),
        dict(multi_hop_density="confident"),
        dict(domain_support_count=-1),
        dict(aperture=0.5),
    ):
        with pytest.raises(ValueError):
            _features(**bad)
    with pytest.raises(TypeError):
        _features(verbal_confidence=0.99)
    for outcome in (CognitiveOutcome(), CognitiveOutcome(support="UNAVAILABLE")):
        model.observe(_features(), outcome, seq=1)
    for bad in (
        dict(workshop_error=1),
        dict(support="sure"),
        dict(truncated="yes"),
        dict(chronology_violations=("unknown",)),
    ):
        with pytest.raises(ValueError):
            model.observe(_features(), CognitiveOutcome(**bad), seq=1)
    assert model.save_state() == initial
    first = model.observe(_features(), CognitiveOutcome(support="UNSUPPORTED"), seq=1)
    assert first.p_error == 0.5
    assert model.calibration.brier == 0.25 and model.calibration.ece == 0.5
    assert model.recent_error_ema > 0.5
    assert model.predict(_features()).p_error > 0.5
    state = model.save_state()
    with pytest.raises(ValueError):
        model.observe(_features(), CognitiveOutcome(parse_failed=False), seq=1)
    assert state == model.save_state()
    with pytest.raises(ValueError):
        model.load_state(state[:-1])


def test_only_witnessed_errors_teach_once_including_bound_owner_picks():
    from core.cognition.self_chronology import ApertureCoverage, SelfEvent, verify_draft_chronology
    from core.plastic.competence_proprioceptor import CompetenceProprioceptor, CognitiveOutcome
    from core.plastic.meaning_ledger import CorrectionEvent, PickReceipt, TargetRef

    pick = PickReceipt("p1", "owner", "standing", "cue", TargetRef("entity", "A"))
    wrong = CorrectionEvent(
        "c1", "owner", "standing", "cue", "reject", pick_seq=9, rejects=(pick.selected,)
    )

    def correction(event, auth=True):
        return CognitiveOutcome.from_correction(
            event, pick=pick, pick_seq=9, owner_authenticated=auth
        )

    assert correction(wrong).error is True
    assert replace(correction(wrong), support="SUPPORTED").error is True
    assert (
        correction(replace(wrong, operation="rebind", binds=TargetRef("entity", "B"))).error is True
    )
    assert (
        correction(replace(wrong, operation="confirm", rejects=(), binds=pick.selected)).error
        is False
    )
    assert correction(wrong, False).error is None
    for kw in (
        dict(pick_seq=None),
        dict(pick_seq=8),
        dict(cue="other"),
        dict(speaker_id="other"),
        dict(rejects=(TargetRef("entity", "B"),)),
        dict(operation="retract", rejects=(), retracts_seq=2),
    ):
        assert correction(replace(wrong, **kw)).error is None
    violation = verify_draft_chronology(
        "attempt #2 at 00:00:09", [SelfEvent("skill_attempt", 2, 5)]
    )
    errors = [
        correction(wrong),
        CognitiveOutcome(workshop_error=True),
        CognitiveOutcome(stress_failed=True),
        CognitiveOutcome(chronology_violations=violation),
        CognitiveOutcome(parse_failed=True),
        CognitiveOutcome(truncated=True, support="SUPPORTED"),
    ]
    model = CompetenceProprioceptor()
    for i, outcome in enumerate(errors, 1):
        assert outcome.error is True
        model.observe(_features(), outcome, seq=i)
    assert model.calibration.trials == len(errors)
    assert model.predict(_features()).route == "verify_in_workshop"
    for i in range(20, 90):
        model.observe(_features(), CognitiveOutcome(support="SUPPORTED"), seq=i)
    assert model.predict(_features()).route == "direct"
    # High average competence cannot turn an empty page into an exhaustive search.
    window = _features(aperture=ApertureCoverage(19, 20, match_count=0, scope="lifetime"))
    assert model.predict(window).p_error < 0.5
    assert model.predict(window).route == "bind_epistemic_limit"


def _synthetic_turns(n, seed):
    """Independent coin flips conditional on hidden state. Surface variables have no causal role."""
    from core.cognition.self_chronology import ApertureCoverage

    rng = Random(seed)
    for _ in range(n):
        tokens, seen, support = rng.randint(100, 1000), rng.randint(1, 100), rng.randrange(12)
        temporal = rng.random()
        f = _features(
            prompt_tokens=tokens,
            aperture=ApertureCoverage(seen, 100),
            recall_entropy=rng.random(),
            multi_hop_density=rng.random(),
            arithmetic_density=rng.random(),
            temporal_density=temporal,
            domain_support_count=support,
        )
        pressure = tokens / 1000
        risk = (
            4.0 * (pressure - 0.55)
            + 4.6 * (0.5 - seen / 100)
            + 2.4 * (support < 3)
            + 3.4 * (temporal - 0.5)
            + 1.5 * (pressure > 0.8 and seen < 30)
            - 0.85
        )
        draw = rng.random()
        difficulty, confidence = rng.random(), rng.uniform(0.78, 0.99)
        error = int(draw < 1 / (1 + np.exp(-risk)))
        yield f, error, difficulty, confidence


def _auc(labels, predictions):
    margins = predictions[labels == 1, None] - predictions[labels == 0]
    return (np.count_nonzero(margins > 0) + 0.5 * np.count_nonzero(margins == 0)) / margins.size


def _paired_brier_test(delta):
    """99% percentile CI and two-sided null-centered paired bootstrap, with finite-draw correction."""
    rng = np.random.default_rng(26242)
    samples = rng.choice(delta, size=(10000, len(delta))).mean(axis=1)
    low, high = np.quantile(samples, [0.005, 0.995])
    p = (1 + np.count_nonzero(abs(samples - delta.mean()) >= abs(delta.mean()))) / (
        len(samples) + 1
    )
    return low, high, p


def test_privileged_error_discrimination_on_300_frozen_holdouts():
    from core.plastic.competence_proprioceptor import CompetenceProprioceptor, CognitiveOutcome

    model = CompetenceProprioceptor()
    assert 0 < model.parameter_count < 100_000
    # Train a surface-only logistic comparator on exactly the same prefix.
    surface = np.zeros(2)
    losses, train_labels, forecasts = [], [], []
    for seq, (f, error, difficulty, _) in enumerate(_synthetic_turns(2400, 41), 1):
        x = np.array([1.0, 2 * difficulty - 1])
        surface += 0.15 / np.sqrt(1 + seq / 100) * (error - 1 / (1 + np.exp(-surface @ x))) * x
        forecast = model.predict(f)
        outcome = CognitiveOutcome(support="UNSUPPORTED" if error else "SUPPORTED")
        assert model.observe(f, outcome, seq=seq) == forecast
        losses.append((forecast.p_error - error) ** 2)
        train_labels.append(error)
        forecasts.append(forecast.p_error)
    assert model.calibration.trials == 2400
    assert model.calibration.brier == pytest.approx(np.mean(losses))
    assert 0 <= model.calibration.ece < 0.1
    bins = np.minimum((np.array(forecasts) * 10).astype(int), 9)
    errors = np.array(forecasts) - train_labels
    expected_ece = sum(abs(errors[bins == i].sum()) for i in range(10)) / len(errors)
    assert model.calibration.ece == pytest.approx(expected_ece)
    state = model.save_state()
    with TemporaryFile() as disk:
        disk.write(state)
        disk.flush()
        os.fsync(disk.fileno())
        disk.seek(0)
        restored = CompetenceProprioceptor.load_state(disk.read())
    assert restored.save_state() == state
    timings, wall, results = [], [], []
    for f, error, difficulty, confidence in _synthetic_turns(300, 98):
        start = perf_counter_ns()
        t0 = thread_time_ns()
        prediction = model.predict(f)
        timings.append(thread_time_ns() - t0)
        wall.append(perf_counter_ns() - start)
        assert prediction == restored.predict(f)
        assert 0 <= prediction.p_error <= 1
        results.append(
            (
                error,
                prediction.p_error,
                1 / (1 + np.exp(-surface @ [1.0, 2 * difficulty - 1])),
                1 - confidence,
            )
        )
    assert state == model.save_state() == restored.save_state()
    labels, own, surface_only, verbal = np.array(results).T
    auc = _auc(labels, own)
    brier = (own - labels) ** 2
    bins = np.minimum((own * 10).astype(int), 9)
    heldout_ece = sum(abs((own - labels)[bins == i].sum()) for i in range(10)) / len(own)
    assert heldout_ece < 0.1
    cpu_ms, wall_ms = np.percentile(timings, 95) / 1e6, np.percentile(wall, 95) / 1e6
    print(
        f"heldout={len(own)} errors={int(labels.sum())} AUROC={auc:.5f} Brier={brier.mean():.5f} "
        f"heldout_ECE={heldout_ece:.5f} prequential_ECE={model.calibration.ece:.5f} params={model.parameter_count} "
        f"cpu_p95_ms={cpu_ms:.5f} wall_p95_ms={wall_ms:.5f} bytes={len(state)}"
    )
    assert cpu_ms < 0.5 and wall_ms < 0.5
    prevalence = np.full_like(own, np.mean(train_labels))
    for name, baseline in (
        ("surface", surface_only),
        ("verbal", verbal),
        ("prevalence", prevalence),
    ):
        base_auc = _auc(labels, baseline)
        scores = (baseline - labels) ** 2
        low, high, p = _paired_brier_test(scores - brier)
        print(
            f"{name} AUROC={base_auc:.5f} delta={auc - base_auc:+.5f} Brier={scores.mean():.5f} "
            f"paired_improvement_99%_CI=[{low:.5f}, {high:.5f}] p={p:.6f}"
        )
        assert auc - base_auc >= 0.15 and low > 0 and p < 0.01
    # A checkpoint must resume learning identically too.
    for learner in (model, restored):
        learner.observe(_features(), CognitiveOutcome(parse_failed=True), seq=2401)
    assert model.save_state() == restored.save_state()
